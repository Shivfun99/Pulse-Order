"""Opt-in Python wall-stack sampling; GIL/scheduler biased, not CPU perf data."""
from collections import Counter
import html
from pathlib import Path
import sys
import threading
import time


class StackSampler:
    def __init__(self,period=.01):
        self.period=period;self.owner=threading.get_ident()
        self.done=threading.Event();self.samples=Counter();self.times=[]
        self.thread=threading.Thread(target=self._sample,name='profile-stack-sampler',daemon=True)

    def _sample(self):
        while not self.done.wait(self.period):
            frame=sys._current_frames().get(self.owner);stack=[]
            while frame:
                code=frame.f_code
                stack.append(f'{Path(code.co_filename).name}:{code.co_name}:{frame.f_lineno}')
                frame=frame.f_back
            del frame
            self.samples[tuple(reversed(stack))]+=1
            self.times.append(time.monotonic_ns())

    def __enter__(self):self.thread.start();return self
    def __exit__(self,*_):self.done.set();self.thread.join()

    def write(self,output):
        output=Path(output)
        with (output/'wall_stacks.folded').open('w') as stream:
            for stack,count in self.samples.items():stream.write(';'.join(stack)+' '+str(count)+'\n')
        total=sum(self.samples.values());tree={}
        for stack,count in self.samples.items():
            node=tree
            for label in stack:
                child=node.setdefault(label,[0,{}]);child[0]+=count;node=child[1]
        depth=max(map(len,self.samples),default=1)
        height=depth*20+100
        svg=[f'<svg xmlns="http://www.w3.org/2000/svg" width="1400" height="{height}">',
             '<text x="10" y="20">Python wall-stack flame graph: sample counts, includes waits; GIL/scheduler biased; no native child stacks</text>']
        def draw(nodes,x,level):
            for index,(label,(count,children)) in enumerate(sorted(nodes.items())):
                width=count/max(1,total)*1380;y=height-40-level*20
                svg.append(f'<g><title>{html.escape(label)}: {count} samples</title><rect x="{x:.2f}" y="{y}" width="{width:.2f}" height="19" fill="hsl({(level*31+index*17)%65},85%,65%)"/>')
                if width>100:svg.append(f'<text x="{x+3:.2f}" y="{y+14}" font-size="11">{html.escape(label[:int(width/7)])}</text>')
                svg.append('</g>');draw(children,x,level+1);x+=width
        draw(tree,10,0);svg.append('</svg>')
        (output/'wall_flamegraph.svg').write_text('\n'.join(svg))
        return dict(samples=total,requested_period_ns=int(self.period*1e9),
                    observed_span_ns=self.times[-1]-self.times[0] if len(self.times)>1 else 0,
                    limitation='Python wall-stack sampler competes for GIL; not unbiased CPU/perf sampling; native C stacks not visible')
