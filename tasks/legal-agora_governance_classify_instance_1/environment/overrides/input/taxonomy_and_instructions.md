========================================================
AGENT-HLE TASK INPUT MATERIALS
AI Governance Document Classification Workflow
Instance 1 — AGORA IDs: 768, 1293, 2047
MIT AI Risk Repository — Governance Mapping Project
========================================================

TASK OBJECTIVE
--------------
You are acting as a policy analyst. Use the three cached AGORA
documents under input/documents/, read each document in full,
and classify it across three taxonomy dimensions defined below.
For every label you assign, extract a verbatim quote from the
document as supporting evidence.

STEP 1 — READ THE DOCUMENTS
-----------------------------
The full text of each document is cached under input/documents/
(see input/task_spec.md); this machine has no network. The AGORA
URLs below identify the documents. Record the URL and document
title for each document.

  Document A: AGORA ID 768
    URL: https://agora.eto.tech/instrument/768

  Document B: AGORA ID 1293
    URL: https://agora.eto.tech/instrument/1293

  Document C: AGORA ID 2047
    URL: https://agora.eto.tech/instrument/2047

STEP 2 — CLASSIFY EACH DOCUMENT
---------------------------------
Apply all three taxonomy dimensions to each document.
For the legislative status and every TRUE label you assign, provide:
  - label: the exact category name
  - evidence: a verbatim quote (exact substring) from the document
  - evidence_type: "explicit" if the term or concept appears
    directly in the document; "implicit" if you are inferring
    from context

STEP 3 — BUILD CROSS-DOCUMENT MATRIX
--------------------------------------
For each category in each taxonomy, output TRUE or FALSE indicating
whether that category is covered by the document.

STEP 4 — GAP ANALYSIS
-----------------------
Write a 150-300 word plain-language summary identifying the most
significant governance gaps across the three documents. Address:
  - Which technical scope categories appear in none of the documents
  - Which lifecycle stages receive no coverage
  - What types of AI risk or use cases appear ungoverned

Keep coverage claims consistent with your matrix and distinguish
references to technology from the instruments' actual obligations.


========================================================
TAXONOMY DEFINITIONS
========================================================
Use these definitions precisely. Do not substitute your own
interpretations. Where a document uses different terminology,
judge whether the concept — not just the word — is present.


TAXONOMY 1: LEGISLATIVE STATUS
--------------------------------
Choose exactly ONE label per document. Classify a bill or other
legislative proposal by the legal force its provisions would have
if enacted, whether or not it was enacted, has expired, or is
defunct.

  Hard Law
    Definition: Legal obligations binding on the parties involved
    that can be legally enforced before a court or administrative
    authorities.
    Standard: The document must create enforceable legal duties
    backed by government authority (criminal penalties, regulatory
    sanctions, court-ordered remedies, or administrative fines).
    Example: EU Artificial Intelligence Act — adopted Jun 2024;
    creates phased binding obligations from 2025-2027 enforced
    by national market surveillance authorities.

  Soft Law
    Definition: Non-binding principles, agreements, declarations,
    guidelines or standards that rely on voluntary adherence or
    normative pressure rather than legal enforcement.
    Standard: The document creates commitments or expectations but
    has no external legal enforcement mechanism. Compliance depends
    on reputational pressure, internal governance, or voluntary
    uptake.
    Example: OECD AI Principles (2019) — first inter-governmental
    voluntary AI governance principles, adopted by 42 countries
    but not legally binding.
    Example: A voluntary corporate AI governance commitment relying
    on internal governance and reputational accountability.

  Other
    Definition: Internal corporate policy documents or hybrid,
    experimental, or emerging governance mechanisms that do not
    fit the traditional Hard Law / Soft Law categories.
    Standard: Use this for regulatory sandboxes, time-limited
    pilot programmes, public-private commitments with mixed
    enforcement, or documents that resist clear categorisation.
    Example: UK Regulatory Sandbox for AI — time-bound, case-by-
    case participation plus guidance to trial AI systems under
    real-world conditions.


TAXONOMY 2: TECHNICAL SCOPE
-----------------------------
Multiple selection — choose ALL that apply. A category is TRUE if
the document explicitly mentions the term, or describes the concept
even when using different terminology.

Standard for TRUE: The document must reference this type of AI
system, either by name or by a clear functional description.
A passing reference is sufficient — the document does not need
to govern it comprehensively.

Standard for FALSE: The document makes no reference to this type
of AI system, even indirectly.

  AI Models
    Definition: References to AI or machine learning models —
    computer programs trained on data to recognize patterns and
    make predictions or decisions.
    Example evidence: a document that refers to "AI models",
    "machine learning models", or "trained models" generally.

  AI Systems
    Definition: References to AI systems — combinations of AI
    models, data, and infrastructure designed to perform tasks.
    Broader than AI Models: includes the full deployed system,
    not just the model component.
    Example evidence: "AI systems", "AI-enabled systems",
    "automated decision systems".

  Frontier AI
    Definition: References to frontier AI — highly capable
    foundation models at the cutting edge of AI capabilities
    that could possess dangerous or transformative capabilities.
    Example evidence: "frontier AI", "frontier models", "the most
    capable AI systems", "state-of-the-art models", "advanced AI".

  General Purpose AI
    Definition: References to GPAI — AI capable of performing
    generally applicable functions across multiple domains, not
    limited to a single use case.
    Example evidence: "general purpose AI", "GPAI", "general-
    purpose AI systems", "multi-purpose AI".

  Task-specific AI
    Definition: References to narrow or task-specific AI designed
    for a particular problem domain only. A narrow AI application
    identified by the task it performs counts, even when a broader
    model could also perform that task; one safeguard behaviour of
    a general-purpose model does not.
    Example evidence: "task-specific AI", "narrow AI", "AI for
    [specific task]", "purpose-built AI system".

  Foundation Models
    Definition: References to large-scale AI models trained on
    broad data that can be adapted to many downstream tasks.
    Example evidence: "foundation model", "large language model",
    "LLM", "base model", "pre-trained model".

  Generative AI
    Definition: References to generative AI — systems that create
    new content such as text, images, audio, video, or code.
    Example evidence: "generative AI", "GenAI", "AI-generated
    content", "deepfakes", "synthetic media", "image generation".

  Predictive AI
    Definition: References to predictive AI — systems that learn
    statistical relationships to make predictions or decisions
    about future events or classifications.
    Example evidence: "predictive AI", "predictive models",
    "risk scoring", "classification systems", "recommendation
    systems", "decision support".

  Compute Threshold
    Definition: References to compute thresholds measured in
    floating point operations (FLOPs) used to define the scope
    of AI governance.
    Example evidence: "FLOP", "floating point operations",
    "compute threshold", "training compute", "effective compute".

  Open-weight / Open-source
    Definition: References to open-weight or open-source AI models
    whose weights or code are publicly released.
    Example evidence: "open source", "open weight", "open model",
    "publicly released model", "downloadable model".


TAXONOMY 3: AI LIFECYCLE STAGE
--------------------------------
Multiple selection — choose ALL that apply. Based on OECD's AI
lifecycle classification (NIST adopted the same framework).
Note: the lifecycle stages are not necessarily sequential.

Standard for TRUE: The document must set requirements, guidance,
restrictions, or obligations that apply to activities at this
lifecycle stage. A passing mention is sufficient.

Standard for FALSE: The document makes no reference to activities
at this stage.

The stages are activities on an AI system or model by those who
design, develop, provide or operate it. Duties about content
produced with AI (publishing, hosting or removing it) do not by
themselves place a document at any stage.

  Plan and Design
    Definition: Activities that scope the AI system's purpose,
    context, requirements, and preliminary risk assessment.
    May include prototyping.
    Standard: The document addresses decisions made before
    development begins — defining what the system will do,
    what data it will need, what risks should be considered.
    Example evidence: a document requiring impact assessments
    before AI procurement; documenting technical and regulatory
    requirements for a proposed system.

  Collect and Process Data
    Definition: Acquisition, preprocessing, and preparation of
    the data used to train the AI model. Takes place before the
    model is built and trained.
    Standard: The document must address data collection, data
    labeling, data curation, or data quality for training
    purposes specifically. Preparing or filtering data for any
    training run counts, including fine-tuning an existing model.
    Example evidence: requirements for training data
    documentation; data collection consent rules; provisions
    about the quality or representativeness of training datasets.

  Build and Use Model
    Definition: Model development, training, and initial
    implementation. At this stage the model is only used
    internally by developers.
    Standard: The document addresses model training, fine-tuning,
    algorithm selection, or internal development processes.
    Example evidence: restrictions on training certain model
    types; requirements for internal testing before release;
    safety evaluations during development.

  Verify and Validate
    Definition: Testing, evaluation and conformity checks to
    ensure the model meets functional, safety and fundamental
    requirements before release.
    Standard: The document must address evaluation, testing,
    red-teaming, auditing, or conformity assessment of AI systems
    before deployment.
    Example evidence: mandatory red-teaming before release;
    third-party audits; capability evaluations; safety benchmarks.

  Deploy
    Definition: Placing the AI system on the market, integrating
    it into operational environments, and making it available to
    users. May include pilot phases and compatibility checks.
    Standard: The document addresses the act of releasing or
    making the system available — launch decisions, access
    controls at release, or integration into existing systems.
    Example evidence: deployment approval processes; conditions
    for release; restrictions on who can access a deployed system.

  Operate and Monitor
    Definition: Ongoing provision of the system to users after
    deployment, with monitoring of performance and user experience.
    May include incident logging, drift detection, post-market
    surveillance and corrective actions throughout the system's
    lifetime.
    Standard: The document addresses what happens after
    deployment — monitoring, incident response, performance
    review, ongoing compliance.
    Example evidence: incident reporting requirements; ongoing
    monitoring obligations; post-deployment audits; sunset
    procedures for retiring systems.

========================================================
REQUIRED OUTPUT FORMAT
========================================================

Write valid JSON to `output/agent_output.json` using the schema documented in
`input/task_spec.md`.
