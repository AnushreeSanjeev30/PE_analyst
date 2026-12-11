"""Imports every module that registers a job kind, so a worker knows all of them.

Add a line here when a new module calls ``pe_analyst.jobs.runner.register``.
"""

import pe_analyst.deals.api  # noqa: F401 - registers "deal_analysis"
import pe_analyst.document_intelligence.ingestion  # noqa: F401 - registers "document_processing"
