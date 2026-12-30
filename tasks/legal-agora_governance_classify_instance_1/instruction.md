You are working on a Linux machine as a policy analyst.

Visible task files:
- `/media/user/data/agenthle/legal/agora_governance_classify_instance_1/base/input/task_spec.md`
- `/media/user/data/agenthle/legal/agora_governance_classify_instance_1/base/input/taxonomy_and_instructions.md`
- `/media/user/data/agenthle/legal/agora_governance_classify_instance_1/base/input/document_index.json`
- `/media/user/data/agenthle/legal/agora_governance_classify_instance_1/base/input/documents/`

Your task:
1. Read `task_spec.md`, the taxonomy instructions, and all three cached document text files.
2. Record each source's title and URL from the index. Classify AGORA IDs 768, 1293, and 2047 across legislative status, technical scope, and AI lifecycle stage, giving a decision for every category.
3. For the legislative status and every TRUE label, provide a supporting verbatim quote from the corresponding cached text and mark the evidence as explicit or implicit.
4. Produce a cross-document matrix and a 150-300 word gap analysis consistent with your classification and the reach of the cached instruments.
5. Write valid JSON to:
   - `/media/user/data/agenthle/legal/agora_governance_classify_instance_1/base/output/agent_output.json`

Rules:
- Do not modify files under `input/`.
- Use the cached documents under `input/documents/` as the evidence source; the machine has no network.
- Keep the final deliverable at exactly `/media/user/data/agenthle/legal/agora_governance_classify_instance_1/base/output/agent_output.json`.
- `task_spec.md` describes the output schema and how it is scored.

Complete the task fully autonomously; no user will intervene.
When finished, terminate all child processes you started.
The user will evaluate your performance based on your delivered artifacts.
