"""When is Wren stuck? Counting only: no I/O, no model, no word of Wren's is taken for it.

A step is one tool with equal or nearly equal arguments. It is stuck after 3 failures with an error already seen, or 6 failures of
any kind, or 3 identical results in a row with nothing changed in between. A new error is progress and is not counted. A refusal
(tool rules, approvals, the owner's no, the sandbox) is not a failure and never counts, so no refusal can bring Claude in.
Waiting and polling never count. First time: one fresh attempt. Second time: takeover. Third time: stop.
Counts live in memory, per conversation, with subagents counted under the conversation that started them.
"""
import difflib
import re

LIMIT, HARD_LIMIT = 3, 6
REFUSED = re.compile(r"BLOCKED|NOT DONE|needs? (the )?(owner|approval)|approv|den(y|ied)|declin|reject(ed)? by|refus|not (allowed|permitted|authori[sz]ed)|"
                     r"unauthori[sz]ed|forbidden|permission|withdrawn|interrupted|cancell?ed|read-only file system", re.I)
NO_SERVER = re.compile(r'connection refused|econnrefused|refused to connect', re.I)      # a fault, not a refusal by a rule
POLL_TOOL = re.compile(r'(^|_)(status|poll|wait|get_result|progress|logs?|process_manage|list)$')
POLL_ACTION = {'list', 'status', 'get', 'poll', 'wait', 'log', 'logs', 'info', 'read'}
POLL_STATE = re.compile(r'"?(state|status)"?\s*[:=]\s*"?(running|pending|queued|waiting|in[_ ]progress|building|starting)', re.I)
POLL_COMMAND = re.compile(r'^\s*(sleep|tail|watch|ps|pgrep|jobs|wait|systemctl status|docker (ps|logs))\b')
CHANGES = {'write_file', 'patch', 'terminal', 'execute_code', 'pkg_install', 'skill_manage'}


def values(v):
    if isinstance(v, dict):
        return ' '.join(values(v[k]) for k in sorted(v, key=str))
    return ' '.join(map(values, v)) if isinstance(v, list) else str(v)


def norm(text):
    """Same text apart from case, spacing, numbers, ids and times."""
    text = re.sub(r'\b[0-9a-f]{8,}\b|\d+', '0', str(text).lower()[:6000])
    return re.sub(r'\s+', ' ', text).strip()


def alike(a, b, ratio):
    if a == b:
        return True
    if min(len(a), len(b)) < 40 or min(len(a), len(b)) < ratio * max(len(a), len(b)) * 0.8:
        return False
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= ratio


def refused(result):
    return bool(REFUSED.search(NO_SERVER.sub('', result[:4000] + '\n' + result[-1000:])))


def polling(tool, args, result):
    args = args if isinstance(args, dict) else {}
    return bool(POLL_TOOL.search(tool) or args.get('action') in POLL_ACTION or POLL_STATE.search(result[:3000])
                or POLL_COMMAND.match(str(args.get('command') or '')))


class Step:
    def __init__(self, tool, args):
        self.tool, self.args, self.key = tool, args, norm(values(args))
        self.errors, self.seen = [], []
        self.reset()

    def reset(self):
        self.count = self.total = self.same = 0
        self.last = None


class Task:
    """One conversation. phase: '' -> retry -> child -> after -> claude -> apply -> over"""

    def __init__(self):
        self.goal, self.steps, self.phase, self.step, self.ignored = '', [], '', None, 0
        self.tried, self.refused, self.why, self.paths, self.notices = [], [], '', set(), []
        self.replies, self.job = [], None

    def find(self, tool, args):
        key = norm(values(args))
        return next((s for s in self.steps if s.tool == tool and alike(s.key, key, 0.9)), None)

    def add(self, tool, args):
        step = Step(tool, args)
        self.steps.append(step)
        del self.steps[:-60]
        return step

    def locked(self, tool, args):
        return self.phase in ('retry', 'child', 'claude', 'over') and self.step is not None and self.find(tool, args) is self.step


class Counter:
    def __init__(self):
        self.tasks, self.root = {}, {}

    def task(self, session):
        root = self.root.get(session, session)
        if root not in self.tasks:
            while len(self.tasks) > 500:
                self.tasks.pop(next(iter(self.tasks)))
            self.tasks[root] = Task()
        return self.tasks[root]

    def is_child(self, session):
        return session in self.root

    def before(self, session, tool, args):
        """A verdict if this call is the stopped step and must not run. Ignoring the stop three times counts as the failed retry."""
        t = self.task(session)
        if not t.locked(tool, args):
            return None
        if t.phase == 'retry':
            t.ignored += 1
            if t.ignored >= LIMIT:
                return self._strike(t, t.step)
        return 'stopped'

    def after(self, session, tool, args, result, failed):
        """What to do now: None, 'retry' (fresh attempt), 'claude' (takeover), 'over' (give up) or 'stopped'."""
        t = self.task(session)
        if refused(result) and (failed or result.lstrip().startswith(('BLOCKED', 'NOT DONE', '{"error"'))):
            if tool not in t.refused:
                t.refused.append(tool)
            return None
        step = t.find(tool, args)
        if not failed:
            if tool in CHANGES:                         # something changed: an identical result later is a new observation
                for s in t.steps:
                    if s is not step:
                        s.same = 0
            if polling(tool, args, result):
                return None
            step = step or t.add(tool, args)
            exact = (values(args), result)
            step.same = step.same + 1 if step.last == exact else 1
            step.last, step.count, step.total = exact, 0, 0
            if step.same >= LIMIT:
                step.errors.append('the same result %d times in a row: %s' % (step.same, result[:1500]))
                return self._strike(t, step)
            if step is t.step and t.phase in ('after', 'apply'):        # the stuck step works now
                t.phase, t.step = '', None
            return None
        step = step or t.add(tool, args)
        step.same, step.last, error = 0, None, norm(result[-3000:])
        known = any(alike(error, e, 0.85) for e in step.seen)
        if not known:
            step.seen = (step.seen + [error])[-8:]
        step.args, step.total = args, step.total + 1
        step.errors = (step.errors + [result[-3000:]])[-LIMIT:]
        if known or not step.count:
            step.count += 1
        return self._strike(t, step) if step.count >= LIMIT or step.total >= HARD_LIMIT else None

    def _strike(self, t, step):
        if step not in t.tried:
            t.tried.append(step)
        # While the fresh attempt runs, or while Wren ignores the stop, anything that gets stuck is that same part of the task.
        if t.phase in ('retry', 'child') or (step is t.step and t.phase == 'after'):
            t.phase = 'claude'
            return 'claude'
        if t.phase == 'claude' or (step is t.step and t.phase == 'over'):
            return 'stopped'
        if step is t.step and t.phase == 'apply':
            t.phase = 'over'
            return 'over'
        t.phase, t.step, t.ignored, t.tried = 'retry', step, 0, [step]
        step.reset()
        return 'retry'

    def child_started(self, parent, child):
        root = self.root.get(parent, parent)
        if len(self.root) > 5000:
            self.root.clear()
        self.root[child] = root
        t = self.task(root)
        if t.phase == 'retry':
            t.phase = 'child'

    def child_stopped(self, parent):
        t = self.task(parent)
        if t.phase == 'child':
            t.phase = 'after'
            t.step.reset()

    def result_fetched(self, session, ok):
        """Claude's answer reached Wren: the step may run again. If it gets stuck once more, that is the end."""
        t = self.task(session)
        if t.phase == 'claude' and ok and t.step:
            t.phase = 'apply'
            t.step.reset()

    def reply(self, session, text):
        """A final answer. The same one three times in a row is a stuck step too."""
        t, key = self.task(session), norm(text)
        if len(key) < 40:
            return None
        t.replies = (t.replies + [key])[-LIMIT:]
        if len(t.replies) < LIMIT or any(not alike(key, r, 0.95) for r in t.replies):
            return None
        t.replies = []
        step = t.find('reply', {}) or t.add('reply', {})
        step.errors = ['gave the same answer three times: ' + text[:1500]]
        return self._strike(t, step)
