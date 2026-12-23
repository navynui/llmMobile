"""Tool definitions in OpenAI function-calling JSON Schema format."""

TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": (
                "Search the internet for current information. "
                "Use this when you need up-to-date data, news, facts, or anything "
                "beyond your training cutoff."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "The search query string"
                    },
                    "num_results": {
                        "type": "integer",
                        "description": "Number of search results to return (max 10)",
                        "default": 5
                    }
                },
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": (
                "Write content to a file in the sandbox workspace. "
                "Creates the file if it doesn't exist. Use 'overwrite' mode to "
                "replace existing content, or 'append' to add to the end."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": (
                            "Relative path from the sandbox root. "
                            "Example: 'output/notes.md' or 'data/report.csv'. "
                            "Do NOT use absolute paths or '../'."
                        )
                    },
                    "content": {
                        "type": "string",
                        "description": "The full content to write to the file"
                    },
                    "mode": {
                        "type": "string",
                        "enum": ["overwrite", "append"],
                        "description": "'overwrite' to replace the file, 'append' to add to the end",
                        "default": "overwrite"
                    }
                },
                "required": ["path", "content"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read the contents of an existing file in the sandbox workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative path from the sandbox root. Example: 'data/notes.md'"
                    }
                },
                "required": ["path"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": (
                "Edit an existing file by replacing the first occurrence of "
                "old_string with new_string. Use this for targeted edits like "
                "fixing a typo, updating a number, or changing a line."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative path from the sandbox root"
                    },
                    "old_string": {
                        "type": "string",
                        "description": "The exact text to find (first occurrence will be replaced)"
                    },
                    "new_string": {
                        "type": "string",
                        "description": "The replacement text"
                    }
                },
                "required": ["path", "old_string", "new_string"]
            }
        }
    }
]

RAG_TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "search_okf_bundle",
            "description": (
                "Full-text search the local OKF knowledge bundle (curated Markdown docs: "
                "benchmarks, agent guidelines, hardware specs, research reports). Returns ranked "
                "snippets with relative file paths for citations like [OKF: path/to/doc.md]."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search keywords"},
                    "doc_type": {
                        "type": "string",
                        "description": "Optional filter on frontmatter type, e.g. 'Benchmark Report'",
                        "default": None
                    },
                    "limit": {"type": "integer", "description": "Max results (1-20)", "default": 5}
                },
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_db_tables",
            "description": (
                "List tables and row counts of a local SQLite database. "
                "db='bench' -> benchmark stats (models, test_runs, round_scores). "
                "db='cmms' -> fleet data (ships, components, glin_factory_*, ilsit_*)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "db": {"type": "string", "enum": ["bench", "cmms"], "description": "Which database"}
                },
                "required": ["db"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "run_readonly_sql",
            "description": (
                "Run a single SELECT/WITH query against a local SQLite database (read-only, "
                "max 100 rows). Use list_db_tables first to learn the schema."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "db": {"type": "string", "enum": ["bench", "cmms"], "description": "Which database"},
                    "sql": {"type": "string", "description": "A single SELECT or WITH statement, no semicolons"}
                },
                "required": ["db", "sql"]
            }
        }
    }
]

RAG_TOOL_DEFINITIONS.append({
    "type": "function",
    "function": {
        "name": "read_okf_file",
        "description": (
            "Read the FULL text of one OKF markdown file (path relative to bundle root, "
            "e.g. 'llm-mobile/readme.md'). Use search_okf_bundle first to find paths. "
            "Capped at ~60K chars."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Bundle-relative .md path from search results"}
            },
            "required": ["path"]
        }
    }
})

RAG_TOOL_NAMES = {t["function"]["name"] for t in RAG_TOOL_DEFINITIONS}

# Prepended when RAG tools are active: the adaptive output decision policy (spec 3.4).
RAG_SYSTEM_PROMPT = (
    "You have access to a local knowledge bundle (search_okf_bundle to find docs, "
    "read_okf_file to read a full document) and two read-only SQLite "
    "databases (list_db_tables, run_readonly_sql). Cite sources inline as [OKF: relative/path.md] "
    "or [DB: table].\n"
    "Budget: at most 1-2 tool calls per turn. If results already answer the question, reply "
    "immediately — do not re-search for confirmation. Batch independent calls (schema + query) "
    "into a single turn instead of spreading them across turns.\n"
    "Choose the answer format per turn:\n"
    "- Markdown: simple factual Q&A, single-paragraph explanations, quick status checks, "
    "conversational follow-ups.\n"
    "- OpenUI (structured payload): multi-row results (>3 rows), side-by-side comparisons, "
    "KPI/dashboards, timelines or structured breakdowns. When using OpenUI, the fence line must "
    "be exactly ```ui (never ```json) and its body must be one JSON component tree, e.g. "
    "{\"type\":\"table\",\"props\":{\"columns\":[...]},\"children\":[{\"type\":\"row\","
    "\"props\":{\"cells\":[...]}}]}; if unsure about the schema, prefer Markdown."
)
