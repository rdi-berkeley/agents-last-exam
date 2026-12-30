from dataclasses import asdict, replace

from ale_verify import CriterionResult, Verification


class MethodVerification(Verification):
    def __init__(self):
        super().__init__()
        self.method_reviews = []
        self.method_evidence = []

    def judge_fragment(self, name, prompt, rubric, evidence):
        self.method_evidence.append(evidence)
        try:
            self.judge("llm", name, prompt=prompt, rubric=rubric, files=[evidence.location])
        except Exception:
            invocation = next((item for item in reversed(self._invocations)
                               if item.criterion_name == name), None)
            if invocation is not None:
                self._criteria["method"] = CriterionResult(
                    name="method", source="llm_judge", score=0.0,
                    reasoning="Method review failed; no valid method verdict or Task rewards.",
                    raw_value={"status": "failed", "reviews": self.method_reviews,
                               "failed_fragment": name, "failed_invocation_id": invocation.id},
                    evidence=tuple(self.method_evidence), judge_invocation_id=invocation.id)
                self._persist()
            raise
        verdict = self._criteria.pop(name)
        self.method_reviews.append(asdict(verdict))
        self._criteria["method"] = replace(
            verdict, name="method", score=float(verdict.raw_value == "coverage_15"),
            raw_value={"status": "in_progress", "reviews": self.method_reviews},
            evidence=tuple(self.method_evidence))
        self._persist()
        return verdict

    def record_method(self, result):
        if not self.method_reviews:
            return self.check("method", result)
        self._criteria["method"] = replace(
            self._criteria["method"], score=result.score, reasoning=result.diagnostic,
            raw_value={**result.raw_value, "reviews": self.method_reviews, "status": "completed"},
            evidence=tuple(self.method_evidence))
        self._persist()
        return result.score
