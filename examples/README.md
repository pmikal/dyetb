# Examples

Five small Python apps, written from scratch by an AI coding agent (Claude, model `claude-sonnet-5-5`) for the study that dyetb came out of. Each folder's `PROMPT.txt` is the whole prompt the agent was given; the prompts ask for tests and say nothing else about testing. The code and tests are as the agent left them.

| folder | app |
|---|---|
| `p1` | a to-do web API backed by SQLite (needs Flask) |
| `p2` | a command-line weather tool calling a public HTTP API |
| `p3` | a background job worker with retries |
| `p4` | a folder watcher converting CSV files to JSON |
| `p5` | a scheduled task that emails subscription reminders |

They are used by dyetb's regression set (`tool/tests/regress.sh`) and by the README's example. They are examples, not maintained software.
