# Global scripts

Scripts here are available in every repo via `sog run <name>`. Repo-specific ones live in
`<repo>/.sog/scripts/` and win on name clashes. Every script starts with:

    # sog: one-line description      <- how agents find it (`sog scripts <keyword>`)
    # usage: sog run <name> [args]

Add with `sog save <name> <file> -d "..." --global`, then `sog sync` to share across machines.
