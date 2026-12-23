from dataclasses import dataclass,field
import threading
from .handles import check,opaque

PROFILES = {'local_4b':'local','cloud_a':'external','cloud_b':'external'}


@dataclass
class MockModelAdapter:
    profile: str
    epoch: int
    reader: list = field(default_factory=list)
    writer: list = field(default_factory=list)
    outcome: str = 'success'
    delay: float = 0
    response_id: str | None = None
    observe: object = None
    context: dict = field(default_factory=dict)
    closed: bool = False
    stopped: threading.Event = field(default_factory=threading.Event)

    def __post_init__(self):
        check(self.profile in PROFILES)
        self.destination = PROFILES[self.profile]
        self.actor_id = 'mock-'+self.profile
        self.context['sentinel'] = opaque('ctx')

    def close(self):
        self.closed = True
        self.context.clear()
        self.stopped.set()

    def infer(self, phase, request, step):
        check(not self.closed,'CANCELLED',409)
        if self.observe:
            self.observe(phase,request)
        if self.delay:
            check(not self.stopped.wait(self.delay),'CANCELLED',409)
        script = self.reader if phase=='read' else self.writer
        if step<len(script):
            value = script[step]
            obj = value(request) if callable(value) else value
        elif phase=='read':
            obj = dict(disposition='CONVERSE',utterance='我在听。',claims=[])
        elif self.outcome=='empty':
            obj = []
        elif self.outcome=='capacity':
            raise ValueError('BUDGET_EXHAUSTED')
        elif self.outcome=='success':
            row = request['records'][0]
            obj = [dict(op='cue',kind='PROSPECTIVE',text='回查：'+row['text'][:250],
                        claimed_source_refs=[row['ref']],trigger_anchors=[])]
        else:
            raise ValueError('FAILED')
        return self.response_id or self.actor_id,obj
