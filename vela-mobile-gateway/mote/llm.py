"""Ada is Mote's reasoning backend. Calls go to the project-a-model-router's OpenAI-compatible endpoint with its bearer key.
Gated: kill switch, VRAM headroom, daily token budget. No time-of-day curfew (removed 2026-12-11: models run 24/7).
Deterministic paths never reach here."""
import datetime, json, subprocess, urllib.error, urllib.request
from .db import now
from . import autonomy
import memgw_mw   # no-op unless MEMGW_ENABLED
from .untrusted import SYSTEM_RULES

# project-a-model-router (loopback). 'qwen-resident' answers with whatever model is loaded and never triggers a GPU swap,
# which suits background reasoning. The old default (127.0.0.1:8130, model 'ada', no key) pointed at an unrelated
# service, so every reasoning job failed.
ROUTER_URL = 'http://127.0.0.1:18890/v1/chat/completions'
ROUTER_MODEL = 'qwen-resident'

class Gate(Exception): pass

def vram_free_mb():
    try:
        o = subprocess.run(['nvidia-smi', '--query-gpu=memory.free', '--format=csv,noheader,nounits'], capture_output=True, text=True, timeout=5).stdout
        return int(o.strip().splitlines()[0])
    except Exception:
        return None

class AdaReasoner:
    def __init__(self, db, url=ROUTER_URL, model=ROUTER_MODEL, api_key='', min_vram_mb=2500, daily_tokens=200_000,
                 vram_probe=vram_free_mb, http=None):
        self.db, self.url, self.model, self.api_key = db, url, model, api_key
        self.min_vram, self.daily, self.probe = min_vram_mb, daily_tokens, vram_probe
        self.http = http or self._http

    def gate(self, t=None):
        if autonomy.check(self.db, 'llm.background') != 'allow': raise Gate('autonomy/paused')
        free = self.probe()
        if free is not None and free < self.min_vram: raise Gate(f'VRAM headroom {free}MB < {self.min_vram}MB')
        day = datetime.date.today().isoformat()
        u = self.db.one("SELECT value FROM usage WHERE day=? AND metric='tokens'", (day,))
        if u and u['value'] >= self.daily: raise Gate('daily token budget')

    def ask(self, prompt, t=None, max_tokens=600):
        self.gate(t)
        prompt = memgw_mw.augment_prompt(prompt)
        body = {'model': self.model, 'max_tokens': max_tokens, 'messages': [{'role': 'system', 'content': SYSTEM_RULES}, {'role': 'user', 'content': prompt}]}
        out = self.http(self.url, body, self.api_key)
        used = out.get('usage', {}).get('total_tokens', max_tokens)
        day = datetime.date.today().isoformat()
        self.db.x("INSERT INTO usage VALUES(?,'tokens',?) ON CONFLICT(day,metric) DO UPDATE SET value=value+?", (day, used, used))
        return out['choices'][0]['message']['content']

    @staticmethod
    def _http(url, body, api_key=''):
        headers = {'Content-Type': 'application/json', 'X-Priority': 'background'}
        if api_key: headers['Authorization'] = f'Bearer {api_key}'
        req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers)
        try:
            return json.loads(urllib.request.urlopen(req, timeout=300).read())
        except urllib.error.HTTPError as e:   # keep the status in the job error instead of a bare traceback
            raise RuntimeError(f'model endpoint {url} returned HTTP {e.code}') from None

def from_env(db, env):
    """Build the reasoner from mote-core's environment (ADA_URL, ADA_MODEL, ADA_KEY_FILE, ADA_MIN_VRAM_MB).
    The VRAM headroom gate defaults to off: through the router, 'qwen-resident' answers with the already-loaded model and
    loads nothing extra, and the router owns GPU scheduling. With the 35B resident only ~1 GB stays free, so the old
    2500 MB requirement would defer every job forever."""
    key_file = env.get('ADA_KEY_FILE', '')
    key = open(key_file).read().strip() if key_file else ''
    return AdaReasoner(db, env.get('ADA_URL') or ROUTER_URL, env.get('ADA_MODEL') or ROUTER_MODEL, key,
                       min_vram_mb=int(env.get('ADA_MIN_VRAM_MB') or 0))
