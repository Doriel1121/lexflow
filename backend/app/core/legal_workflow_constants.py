import enum


class WorkflowType(str, enum.Enum):
    COURT_RESPONSE_BUNDLE = "court_response_bundle"


class WorkflowStatus(str, enum.Enum):
    CREATED = "CREATED"
    INTAKE_RECEIVED = "INTAKE_RECEIVED"
    INGESTING = "INGESTING"
    INGESTION_FAILED = "INGESTION_FAILED"
    AI_ANALYZING = "AI_ANALYZING"
    AI_DRAFTING = "AI_DRAFTING"
    AI_DRAFT_FAILED = "AI_DRAFT_FAILED"
    PENDING_HUMAN_REVIEW = "PENDING_HUMAN_REVIEW"
    IN_HUMAN_REVIEW = "IN_HUMAN_REVIEW"
    REVISION_REQUESTED = "REVISION_REQUESTED"
    APPROVED_FOR_ASSEMBLY = "APPROVED_FOR_ASSEMBLY"
    ASSEMBLING_BUNDLE = "ASSEMBLING_BUNDLE"
    ASSEMBLY_FAILED = "ASSEMBLY_FAILED"
    READY_FOR_COURT_SUBMISSION = "READY_FOR_COURT_SUBMISSION"
    SUBMITTED = "SUBMITTED"
    ARCHIVED = "ARCHIVED"
    CANCELLED = "CANCELLED"


class WorkflowStepStatus(str, enum.Enum):
    PENDING = "PENDING"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    WAITING_FOR_HUMAN = "WAITING_FOR_HUMAN"
    BLOCKED = "BLOCKED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"
    CANCELLED = "CANCELLED"


class WorkflowStepKey(str, enum.Enum):
    INTAKE_CAPTURE = "intake.capture"
    INTAKE_PERSIST_SOURCE_DOCUMENT = "intake.persist_source_document"
    DOCUMENT_OCR = "document.ocr"
    DOCUMENT_AI_ANALYSIS = "document.ai_analysis"
    DRAFT_GENERATE = "draft.generate"
    DRAFT_NORMALIZE_TO_EDITOR_DOC = "draft.normalize_to_editor_doc"
    REVIEW_HUMAN_EDIT = "review.human_edit"
    REVIEW_APPROVE = "review.approve"
    BUNDLE_COLLECT_ATTACHMENTS = "bundle.collect_attachments"
    BUNDLE_REDACT = "bundle.redact"
    BUNDLE_PAGINATE = "bundle.paginate"
    BUNDLE_TABLE_OF_CONTENTS = "bundle.table_of_contents"
    BUNDLE_VALIDATE_SIZE = "bundle.validate_size"
    BUNDLE_CHUNK_FOR_COURT = "bundle.chunk_for_court"
    BUNDLE_FINALIZE = "bundle.finalize"


class WorkflowStepType(str, enum.Enum):
    AUTOMATED = "automated"
    HUMAN = "human"


class LegalArtifactType(str, enum.Enum):
    SOURCE_DOCUMENT = "source_document"
    OCR_TEXT = "ocr_text"
    AI_ANALYSIS = "ai_analysis"
    DRAFT_HTML = "draft_html"
    DRAFT_PDF = "draft_pdf"
    ATTACHMENT = "attachment"
    REDACTION_MANIFEST = "redaction_manifest"
    TABLE_OF_CONTENTS = "table_of_contents"
    FINAL_BUNDLE = "final_bundle"
    COURT_CHUNK = "court_chunk"
    BUNDLE_MANIFEST = "bundle_manifest"


class LegalDraftStatus(str, enum.Enum):
    AI_GENERATED = "AI_GENERATED"
    IN_REVIEW = "IN_REVIEW"
    REVISION_REQUESTED = "REVISION_REQUESTED"
    APPROVED = "APPROVED"
    SUPERSEDED = "SUPERSEDED"


class CourtBundleStatus(str, enum.Enum):
    PENDING = "PENDING"
    ASSEMBLING = "ASSEMBLING"
    FAILED = "FAILED"
    READY = "READY"


class WorkflowActorType(str, enum.Enum):
    SYSTEM = "system"
    USER = "user"
    WORKER = "worker"
    AI = "ai"


class ResponseType(str, enum.Enum):
    """What the firm is filing in response to a court document."""

    STATEMENT_OF_DEFENSE = "statement_of_defense"  # כתב הגנה
    RESPONSE_TO_MOTION = "response_to_motion"  # תגובה לבקשה
    EXTENSION_REQUEST = "extension_request"  # בקשה להארכת מועד
    NOTICE_TO_COURT = "notice_to_court"  # הודעה לבית המשפט
    OTHER = "other"


# Hebrew document title used on the pleading and the package file names.
RESPONSE_TYPE_TITLES = {
    ResponseType.STATEMENT_OF_DEFENSE.value: "כתב הגנה",
    ResponseType.RESPONSE_TO_MOTION.value: "תגובה לבקשה",
    ResponseType.EXTENSION_REQUEST.value: "בקשה להארכת מועד",
    ResponseType.NOTICE_TO_COURT.value: "הודעה לבית המשפט",
    ResponseType.OTHER.value: "מסמך לבית המשפט",
}

# Structure the model must follow for each response type (Israeli civil practice).
RESPONSE_TYPE_GUIDANCE = {
    ResponseType.STATEMENT_OF_DEFENSE.value: (
        "A statement of defence (כתב הגנה). Title: '# כתב הגנה'. After the header, a short section "
        "'## חלק א – תמצית טענות ההגנה' summarising the defence in a few numbered paragraphs, then "
        "'## חלק ב – פירוט טענות ההגנה' answering the claim point by point: for each allegation state "
        "whether it is admitted, denied or not known to the defendant ('מוכחש', 'אינו בידיעת הנתבעת'), "
        "then the facts and arguments. End with the relief: 'אשר על כן, מתבקש בית המשפט הנכבד לדחות את "
        "התביעה ולחייב את התובעת בהוצאות המשפט ובשכר טרחת עורך דין.'"
    ),
    ResponseType.RESPONSE_TO_MOTION.value: (
        "A response to a motion (תגובה לבקשה). Title: '# תגובת <our role> לבקשה' naming the motion. "
        "Open with what the motion asks and our position in one paragraph, then numbered arguments, "
        "then the requested outcome ('אשר על כן, מתבקש בית המשפט הנכבד לדחות את הבקשה ...')."
    ),
    ResponseType.EXTENSION_REQUEST.value: (
        "A request for an extension of time (בקשה להארכת מועד), one page. Title: '# בקשה להארכת מועד'. "
        "State which deadline (from the court decision, with its date) is to be extended, the requested "
        "new date or length, the reasons in two or three numbered paragraphs, that this is the first "
        "request unless the file says otherwise, and the other side's position as "
        "'עמדת הצד שכנגד: ____' when unknown. End with 'אשר על כן, מתבקש בית המשפט הנכבד להורות על "
        "הארכת המועד כמבוקש.'"
    ),
    ResponseType.NOTICE_TO_COURT.value: (
        "A short notice to the court (הודעה לבית המשפט), usually one page, answering a specific "
        "instruction in the court's decision (for example consent to mediation, an update, a date). "
        "Title: '# הודעה מטעם <our role>'. Quote the instruction being answered with its decision date, "
        "give the answer in two to four numbered paragraphs, and do not argue the merits."
    ),
    ResponseType.OTHER.value: (
        "A court document of the kind described in the lawyer's instructions, in standard Israeli court "
        "format with a '# <title>' line."
    ),
}


DEFAULT_COURT_BUNDLE_MAX_CHUNK_BYTES = 30 * 1024 * 1024
DEFAULT_DRAFT_EDITOR_FORMAT = "tiptap_json"

DEFAULT_COURT_RESPONSE_WORKFLOW_STEPS = [
    (WorkflowStepKey.INTAKE_CAPTURE.value, WorkflowStepType.AUTOMATED.value),
    (WorkflowStepKey.INTAKE_PERSIST_SOURCE_DOCUMENT.value, WorkflowStepType.AUTOMATED.value),
    (WorkflowStepKey.DOCUMENT_OCR.value, WorkflowStepType.AUTOMATED.value),
    (WorkflowStepKey.DOCUMENT_AI_ANALYSIS.value, WorkflowStepType.AUTOMATED.value),
    (WorkflowStepKey.DRAFT_GENERATE.value, WorkflowStepType.AUTOMATED.value),
    (WorkflowStepKey.DRAFT_NORMALIZE_TO_EDITOR_DOC.value, WorkflowStepType.AUTOMATED.value),
    (WorkflowStepKey.REVIEW_HUMAN_EDIT.value, WorkflowStepType.HUMAN.value),
    (WorkflowStepKey.REVIEW_APPROVE.value, WorkflowStepType.HUMAN.value),
    (WorkflowStepKey.BUNDLE_COLLECT_ATTACHMENTS.value, WorkflowStepType.AUTOMATED.value),
    (WorkflowStepKey.BUNDLE_REDACT.value, WorkflowStepType.HUMAN.value),
    (WorkflowStepKey.BUNDLE_PAGINATE.value, WorkflowStepType.AUTOMATED.value),
    (WorkflowStepKey.BUNDLE_TABLE_OF_CONTENTS.value, WorkflowStepType.AUTOMATED.value),
    (WorkflowStepKey.BUNDLE_VALIDATE_SIZE.value, WorkflowStepType.AUTOMATED.value),
    (WorkflowStepKey.BUNDLE_CHUNK_FOR_COURT.value, WorkflowStepType.AUTOMATED.value),
    (WorkflowStepKey.BUNDLE_FINALIZE.value, WorkflowStepType.AUTOMATED.value),
]
