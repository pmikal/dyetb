import json
from unittest.mock import Mock

from examples.intent_adapter import invoke


def test_usage_is_reported_by_server():
    server = Mock()
    server.getresponse.return_value.status = 200
    server.getresponse.return_value.read.return_value = json.dumps({
        "choices": [{"message": {"content": '{"requirements": [], "usage": {"cost_usd": 123}}'}}],
        "usage": {"prompt_tokens": 8, "completion_tokens": 10}}).encode()
    result = invoke({"operation": "generate", "spec": "a threshold"}, server, "example")
    assert result["usage"] == dict(input_tokens=8, output_tokens=10)
    assert server.request.call_args.args[1] == "/v1/chat/completions"
