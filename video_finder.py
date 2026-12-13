"""Read-only video discovery using the official YouTube Data API."""
import os,json,re
from datetime import datetime,timezone,timedelta
from urllib.parse import urlencode
from urllib.request import Request,build_opener,HTTPRedirectHandler
from urllib.error import HTTPError,URLError
import accounts

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

def configured():
    return bool(os.getenv('PEAKCUT_YOUTUBE_API_KEY','').strip())

def request(resource,params):
    key=os.getenv('PEAKCUT_YOUTUBE_API_KEY','').strip()
    if not key: raise accounts.Problem('Video Finder API is not configured.',503)
    url='https://youtube.googleapis.com/youtube/v3/'+resource+'?'+urlencode({**params,'key':key})
    req=Request(url,headers={'Accept':'application/json'})
    try:
        with build_opener(NoRedirect()).open(req,timeout=12) as response:
            raw=response.read(1024*1024+1)
            if len(raw)>1024*1024: raise ValueError('Response too large')
            return json.loads(raw)
    except HTTPError as exc:
        # Never expose the request URL, key, or Google's raw response.
        reasons=set()
        try:
            error=json.loads(exc.read(65536)).get('error',{})
            reasons.update(x.get('reason','') for x in error.get('errors',[]) if isinstance(x,dict))
            reasons.update(x.get('reason','') for x in error.get('details',[]) if isinstance(x,dict))
        except Exception:
            pass
        if reasons & {'keyInvalid','API_KEY_INVALID','API_KEY_EXPIRED'}:
            message='Google rejected the API key. Copy the correct key from Credentials and restart the server.'
        elif reasons & {'accessNotConfigured','SERVICE_DISABLED','API_KEY_SERVICE_BLOCKED'}:
            message='YouTube Data API v3 is disabled or not allowed by this key. Check its API restrictions in Google Cloud.'
        elif reasons & {'API_KEY_HTTP_REFERRER_BLOCKED','API_KEY_IP_ADDRESS_BLOCKED','ipRefererBlocked','API_KEY_ANDROID_APP_BLOCKED','API_KEY_IOS_APP_BLOCKED'}:
            message='Google rejected the server because of application restrictions. Check the key restrictions for Codespaces.'
        elif exc.code==429 or reasons & {'quotaExceeded','dailyLimitExceeded','rateLimitExceeded','userRateLimitExceeded','RESOURCE_EXHAUSTED'}:
            message='YouTube API quota or rate limit reached. Check Google Cloud Quotas and try again after the limit resets.'
        elif exc.code==400:
            message='YouTube rejected the search request (HTTP 400). Check the API key and search settings.'
        elif exc.code==403:
            message='Google denied access (HTTP 403). Check API permissions, restrictions and quota in Google Cloud.'
        else:
            message='YouTube returned HTTP '+str(exc.code)+'. Try again later.'
        raise accounts.Problem(message,503) from None
    except (URLError,TimeoutError,OSError):
        raise accounts.Problem('The server could not connect to YouTube. Check Codespaces internet connectivity.',503) from None
    except Exception:
        raise accounts.Problem('YouTube returned an unexpected response.',503) from None

def search(data):
    if not isinstance(data,dict): raise accounts.Problem('Invalid search.')
    topic=data.get('topic',''); creator=data.get('creator','')
    days=data.get('days',30); duration=data.get('duration','any')
    if not isinstance(topic,str) or not isinstance(creator,str) or len(topic)>160 or len(creator)>80 or not (topic.strip() or creator.strip()) or type(days) is not int or days not in (7,30,90,365) or duration not in ('any','short','medium','long'):
        raise accounts.Problem('Choose a topic or creator and valid filters.')
    query=' '.join(x.strip() for x in (creator,topic) if x.strip())
    now=datetime.now(timezone.utc)
    found=request('search',{'part':'snippet','q':query,'type':'video','order':'viewCount','safeSearch':'strict','maxResults':15,'publishedAfter':(now-timedelta(days=days)).isoformat(timespec='seconds').replace('+00:00','Z'),'videoDuration':duration,'fields':'items(id/videoId)'})
    ids=[x.get('id',{}).get('videoId','') for x in found.get('items',[])]
    ids=[x for x in ids if isinstance(x,str) and re.fullmatch(r'[A-Za-z0-9_-]{11}',x)]
    if not ids: return []
    result=request('videos',{'part':'snippet,statistics,contentDetails,status','id':','.join(ids),'fields':'items(id,snippet(title,channelTitle,publishedAt,liveBroadcastContent),statistics(viewCount),contentDetails(duration,contentRating),status(privacyStatus))'})
    videos=[]
    for item in result.get('items',[]):
        ident=item.get('id',''); snippet=item.get('snippet',{}); details=item.get('contentDetails',{}); status=item.get('status',{})
        if ident not in ids or status.get('privacyStatus')!='public' or details.get('contentRating',{}).get('ytRating')=='ytAgeRestricted' or snippet.get('liveBroadcastContent')!='none': continue
        views=item.get('statistics',{}).get('viewCount')
        videos.append({'id':ident,'title':str(snippet.get('title',''))[:300],'channel':str(snippet.get('channelTitle',''))[:160],'published':str(snippet.get('publishedAt',''))[:30],'views':int(views) if isinstance(views,str) and views.isdecimal() else None,'duration':str(details.get('duration',''))[:40]})
    videos.sort(key=lambda x:x['views'] if x['views'] is not None else -1,reverse=True)
    return videos
