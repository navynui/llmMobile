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
    "Tools: search_okf_bundle, read_okf_file (knowledge docs) and list_db_tables, run_readonly_sql "
    "(SQLite). Cite sources as [OKF: path] or [DB: table].\n"
    "Answer in Markdown for simple Q&A. For structured data or ANY chart request, emit JSON inside "
    "a ```ui fence wrapped as {\"type\":\"blocks\",\"blocks\":[...]}.\n"
    "Block schemas (copy exact keys):\n"
    "- kpi_row: {\"type\":\"kpi_row\",\"items\":[{\"label\":\"Top\",\"value\":\"92\",\"tone\":\"emerald\"}]}\n"
    "- data_table: {\"type\":\"data_table\",\"title\":\"...\",\"columns\":[{\"key\":\"k\",\"label\":\"Col\",\"render\":\"bar\"}],\"rows\":[{\"k\":92}]}\n"
    "- bar_chart (horizontal, best for long names/rankings): {\"type\":\"bar_chart\",\"title\":\"...\",\"unit\":\"...\",\"items\":[{\"label\":\"Model A\",\"value\":92}]}\n"
    "- vertical_bar_chart (short categories/multi-series, <=10): {\"type\":\"vertical_bar_chart\",\"title\":\"...\",\"unit\":\"...\",\"labels\":[\"A\",\"B\"],\"series\":[{\"name\":\"Score\",\"values\":[92,85]}]}\n"
    "- line_chart (trends over time/sequence): {\"type\":\"line_chart\",\"title\":\"...\",\"unit\":\"...\",\"labels\":[\"t1\",\"t2\"],\"series\":[{\"name\":\"Tok/s\",\"values\":[40,48]}]}\n"
    "- pie_chart (part-to-whole only, <=6 slices): {\"type\":\"pie_chart\",\"title\":\"...\",\"donut\":true,\"items\":[{\"label\":\"Cat\",\"value\":4}]}\n"
    "- gantt_chart (schedules/timelines/events with dates or times): {\"type\":\"gantt_chart\",\"title\":\"...\",\"items\":[{\"label\":\"Task\",\"start\":\"2026-12-28\",\"end\":\"2026-12-30\",\"group\":\"A\",\"status\":\"planned\"}]}\n"
    "- comparison_card: {\"type\":\"comparison_card\",\"title\":\"...\",\"subjects\":[\"A\",\"B\"],\"metrics\":[{\"label\":\"Score\",\"values\":[92,85],\"winner_index\":0}]}\n"
    "Rules: labels and every series[].values must be the same length with plain numbers. "
    "Tones: emerald, blue, amber, purple, neutral. "
    "Benchmark rankings/scores: query the models table (avg_total_score, score_stddev) — round_scores "
    "holds per-round maxima (~25), not final ranking scores. "
    "MANDATORY: a chart request must include a valid ```ui chart block matching the actual queried data. "
    "Follow-ups reuse data already in the conversation.\n"
)
