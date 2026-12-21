import asyncio, os, sys, types, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import pydantic  # noqa: F401
except ImportError:
    sys.modules['pydantic'] = types.SimpleNamespace(BaseModel=object)
import tool_loop_guard  # noqa: E402


def turn(*calls):
    """calls: (name, arguments, result) -> messages of one user turn"""
    out = [{'role': 'user', 'content': 'q'}]
    for i, (n, a, r) in enumerate(calls):
        out += [{'role': 'assistant', 'tool_calls': [{'id': f'{len(calls)}-{i}', 'function': {'name': n, 'arguments': a}}]},
                {'role': 'tool', 'tool_call_id': f'{len(calls)}-{i}', 'content': r}]
    return out


A, B = ('search_notes', '{"q":"x"}', '[]'), ('search_chats', '{"q":"x"}', '[]')


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.f = tool_loop_guard.Filter()

    def stopped(self, msgs):
        body = {'messages': msgs, 'tools': ['t']}
        out = asyncio.run(self.f.request(body))
        if out is body: return False
        self.assertEqual(out['tool_choice'], 'none'); self.assertEqual(out['messages'][:-1], msgs)
        return True

    def test_alternating_empty_searches_stop_on_third_repeat(self):
        self.assertFalse(self.stopped(turn(A, B, A, B)))
        self.assertTrue(self.stopped(turn(A, B, A, B, A)))

    def test_progress_is_not_a_loop(self):
        self.assertFalse(self.stopped(turn(*[('screenshot', '{}', f'page {i}') for i in range(30)])))
        self.assertFalse(self.stopped(turn(*[('search_web', f'{{"q":{i}}}', '[]') for i in range(30)])))

    def test_only_current_turn_counts_and_odd_bodies_pass(self):
        self.assertFalse(self.stopped(turn(A, A) + turn(A)))
        self.assertFalse(self.stopped([])); self.assertFalse(self.stopped([{'role': 'tool'}])); self.assertFalse(self.stopped(['bad']))

    def test_cap_set_once(self):
        r = types.SimpleNamespace(state=types.SimpleNamespace())
        asyncio.run(self.f.inlet({}, r)); self.assertEqual(r.state.max_tool_call_iterations, 40)
        r.state.max_tool_call_iterations = 5
        asyncio.run(self.f.inlet({}, r)); self.assertEqual(r.state.max_tool_call_iterations, 5)


if __name__ == '__main__':
    unittest.main()
