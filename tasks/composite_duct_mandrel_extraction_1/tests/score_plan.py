import json
import sys

import check


def score(instance, plan):
    result = check.score(instance, plan)
    messages = result["fails"]
    result["fails"] = [message[:400] for message in messages[:20]]
    result["failure_messages_truncated"] = len(messages) > 20 or any(len(message) > 400 for message in messages)
    return result


if __name__ == "__main__":
    print(json.dumps(score(sys.argv[1], sys.argv[2])))
