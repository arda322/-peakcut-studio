"""Local integration checks; no real user videos, network requests or secrets."""
import pathlib,shutil,subprocess,tempfile,unittest
from media_safety import validate_source,MAX_SOURCE_BYTES

@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg required')
class MediaSafetyTests(unittest.TestCase):
    def test_local_mp4_and_reject_playlist(self):
        with tempfile.TemporaryDirectory() as folder:
            sample=pathlib.Path(folder)/'sample.mp4'
            subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-f','lavfi','-i','color=blue:s=320x240:r=25','-t','2','-c:v','libx264','-y',str(sample)],check=True,timeout=30)
            self.assertAlmostEqual(float(validate_source(sample)['format']['duration']),2)
            playlist=pathlib.Path(folder)/'not-video.m3u8'
            playlist.write_text('#EXTM3U\nhttps://example.invalid/test.ts\n')
            with self.assertRaises(ValueError):validate_source(playlist)
    def test_reject_oversized(self):
        with tempfile.TemporaryDirectory() as folder:
            path=pathlib.Path(folder)/'oversized'
            with path.open('wb') as f:f.truncate(MAX_SOURCE_BYTES+1)
            with self.assertRaises(ValueError):validate_source(path)

if __name__=='__main__':unittest.main()
