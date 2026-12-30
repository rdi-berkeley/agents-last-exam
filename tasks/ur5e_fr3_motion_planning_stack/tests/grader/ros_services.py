import time

from common import CandidateFailure


PROBE_TIMEOUTS = {'stage1': 900, 'scene': 900, 'ready': 300, 'cell': 1500}


class ProbeDeadline:
    def __init__(self, mode):
        self.expires = time.monotonic() + PROBE_TIMEOUTS[mode] - 30

    def remaining(self, timeout):
        return max(0.0, min(timeout, self.expires - time.monotonic()))


class ReadOnlyServices:
    def __init__(self, node, spin_until_future_complete, deadline=None):
        self.node = node
        self.spin_until_future_complete = spin_until_future_complete
        self.clients = {}
        self.deadline = deadline

    def remaining(self, timeout):
        return timeout if self.deadline is None else self.deadline.remaining(timeout)

    def client(self, service_type, name):
        key = (service_type, name)
        if key not in self.clients:
            self.clients[key] = self.node.create_client(service_type, name)
        return self.clients[key]

    def call(self, service_type, name, request, timeout=30.0, response_timeout=None):
        discovery_budget = self.remaining(timeout)
        if discovery_budget <= 0:
            raise CandidateFailure(f'probe read deadline exhausted before service {name}')
        client = self.client(service_type, name)
        if not client.wait_for_service(timeout_sec=discovery_budget):
            raise CandidateFailure(f'service {name} not available after {discovery_budget:.1f}s')
        budget = self.remaining(timeout if response_timeout is None else response_timeout)
        started = time.monotonic()
        deadline = started + budget
        pending = []
        try:
            for attempt in range(3):
                if time.monotonic() >= deadline:
                    break
                future = client.call_async(request)
                pending.append(future)
                attempt_deadline = min(deadline, started + budget * (attempt + 1) / 3)
                self.spin_until_future_complete(
                    self.node, future, timeout_sec=max(0.0, attempt_deadline - time.monotonic()))
                for observed in pending:
                    if observed.done():
                        response = observed.result()
                        if response is not None:
                            return response
            raise CandidateFailure(f'service {name} did not answer within {budget:.0f}s')
        finally:
            for future in pending:
                client.remove_pending_request(future)
                if not future.done():
                    future.cancel()

    def call_batch(self, service_type, name, requests, timeout=30.0, response_timeout=None):
        requests = list(requests)
        responses, errors = [], []
        for request in requests:
            try:
                responses.append(self.call(service_type, name, request, timeout, response_timeout))
            except CandidateFailure as error:
                unanswered = len(requests) - len(responses)
                errors.append(f'{error}; {unanswered}/{len(requests)} batch requests unanswered')
                responses.extend([None] * unanswered)
                break
        return responses, errors
