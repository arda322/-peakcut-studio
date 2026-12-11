import unittest
import numpy as np
from peakcut import pick_reactions

class ReactionTests(unittest.TestCase):
    def test_starts_at_screen_change_before_reaction(self):
        n=50
        score=np.full(n,.2)
        audio=np.zeros(n); audio[13]=1.
        screen=np.zeros(n); screen[11]=.9
        speech=np.zeros(n); speech[13:15]=1.
        segments=[{'start':13.2,'end':15.,'text':'No way!','words':[]}]
        result=pick_reactions(score,n,20,1,segments,
            {'audio_burst':audio,'screen_change':screen,'speech':speech})
        self.assertEqual(len(result),1)
        self.assertAlmostEqual(result[0][1],10.82,places=2)
        self.assertAlmostEqual(result[0][2]-result[0][1],20.)

    def test_playback_cue_preserves_opening(self):
        n=50
        segments=[{'start':5.4,'end':6.5,'text':'Watch this!','words':[]}]
        result=pick_reactions(np.ones(n)*.1,n,15,1,segments,{})
        self.assertAlmostEqual(result[0][1],5.22,places=2)

    def test_short_video_fallback(self):
        result=pick_reactions(np.zeros(2),2,30,1,[],{})
        self.assertEqual(len(result),1)
        self.assertEqual(result[0][1:],(0.,2.))

if __name__=='__main__':
    unittest.main()
