"""Streaming, melody-preserving automatic ambience gain. No external services."""
import math
import numpy as np

class NatureAutoMix:
    def __init__(self,sample_rate,names):
        self.sr=sample_rate
        self.names=tuple(names)
        self.gain_db=-12.
        self.frames=0
        self.min_db=None
        self.max_db=None
        self.sum_db=0.
        self.blocks=0
        self.music_energy=0.
    def mix(self,music,backgrounds):
        """Use dry music RMS, transient-sensitive ducking and slow gain transitions.
        Backgrounds already contain source normalization and multi-layer balancing.
        Never apply gain to the dry music.
        """
        if not len(music):return backgrounds
        combined=sum(backgrounds.values())
        out={name:np.empty_like(x) for name,x in backgrounds.items()}
        for start in range(0,len(music),max(1,self.sr//4)):
            end=min(len(music),start+max(1,self.sr//4))
            dry=music[start:end]
            wet=combined[start:end]
            energy=float(np.mean(dry*dry,dtype=np.float64))
            ambient=float(np.mean(wet*wet,dtype=np.float64))
            # Smooth reference level; a short silence should not mute the landscape.
            alpha=math.exp(-(end-start)/(self.sr*3.0))
            if self.frames==0:self.music_energy=energy
            else:self.music_energy=alpha*self.music_energy+(1-alpha)*energy
            level=10*math.log10(max(energy,1e-12))
            reference=10*math.log10(max(self.music_energy,1e-12))
            wet_db=10*math.log10(max(ambient,1e-12))
            peak=20*math.log10(max(float(np.max(np.abs(dry))),1e-6))
            # Aim for audible but subordinate ambience, with extra space for accents.
            desired=max(-58.,min(-28.,reference-14.))
            if level>reference+3 or peak>reference+18:desired-=3.
            target=max(-30.,min(6.,desired-wet_db))
            old=self.gain_db
            tau=.35 if target<old else 2.5
            self.gain_db=target+(old-target)*math.exp(-(end-start)/(self.sr*tau))
            gain=10**(np.linspace(old,self.gain_db,end-start,endpoint=False,dtype=np.float32)/20)
            for name,x in backgrounds.items():out[name][start:end]=x[start:end]*gain[:,None]
            self.frames+=end-start
            self.blocks+=1
            self.sum_db+=self.gain_db
            self.min_db=self.gain_db if self.min_db is None else min(self.min_db,self.gain_db)
            self.max_db=self.gain_db if self.max_db is None else max(self.max_db,self.gain_db)
        return out
    def report(self):
        return {"enabled":True,"method":"dry-music RMS and transient-aware smoothed background gain","layers":list(self.names),"min_adjustment_db":self.min_db,"max_adjustment_db":self.max_db,"mean_adjustment_db":self.sum_db/max(1,self.blocks),"scope":"Audio dynamics-based mixing; not subjective listening approval"}
