"""Every AI the Studio can talk to, and the one door to them (stream C). SPDX-License-Identifier: GPL-3.0-or-later

    base.py      the shapes: Status, Model, Request, Reply, Estimate, Provider
    kinds.py     the six choices: none, claude_code, codex, anthropic, openai_compat, gemini
    consent.py   the table of jobs that hold a yes
    relay.py     the web server on 127.0.0.1 the engines talk to
    cost.py      the estimate, the cost sentence, ai_use.json;  prices.json: the price lists
    env.py       the clean environment for engines and AI programs
    api.py       what the rooms and the job runner import

Nothing else in the app talks to an AI.
"""
