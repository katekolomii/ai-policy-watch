# Keeping the tracker running when people change

This is a plan to act on later. It lists what the tracker depends on, so that nothing is tied to one person when
a student moves on.

## What the tracker depends on

| What | Today | Before a handover |
| --- | --- | --- |
| GitHub repository | A student's personal account | Transfer it to a Beeck Center or Georgetown GitHub organization. Transfers keep issues, history and secrets. |
| Scheduled workflows | Run in this repository | Nothing to do: they move with the repository. |
| Repository secrets | Set by the repository owner. As of December 2026 none of the API keys are set, so the scheduled run only refreshes Legistar and Montgomery County. | Re-enter each key under the organization's own accounts (below). |
| Hamlet API key | Free research access, requested by email | Request a key in the Center's name (help@myhamlet.com) and note who holds it. |
| Open States API key | Free key tied to a personal sign-up | Make a key with a shared Center address. |
| Anthropic API key | Not set yet | Create it in a Center-owned Anthropic organization with a spending limit, so the bill goes to the Center. Expected cost is small (see below). |
| SMTP for the digest email | Not set | Use a Center mailbox or a service account, never a personal password. |
| Team dashboard on claude.ai | Shared from the account that published it | Republish from a Center account, or add a second editor. |
| Database file | A GitHub release asset named `data` in this repository | Moves with the repository. Also back it up somewhere the Center owns. |

## Rules that keep us from boxing ourselves in

- Keys live only in repository secrets or a local `.env` file. No code file names a person or holds a key.
- Every setting a newcomer needs is in `README.md`, and every source explains itself in its first lines.
- Data can always be rebuilt: `tracker.json` is committed, and `python db.py import tracker.json` rebuilds the
  database from it.
- Reference lists (governments, platform registry) are plain CSV files in `data/`, editable without code.
- Paid services have a named owner and a spending limit in this file.

## Rough running costs

- GitHub Actions: free for public repositories. A private repository uses part of the free monthly minutes.
- Hamlet and Open States: free at current use.
- Anthropic: the Claude check reads each new record once with a small model. At a few hundred records a day that
  is a few dollars a month. The talk analysis on transcripts costs more, roughly a cent or two per meeting.

## Handover checklist

1. Transfer the repository to the organization.
2. Re-create each API key under a Center account and update the repository secrets.
3. Run the daily refresh by hand (Actions, then Run workflow) and check the Sources tab.
4. Republish or re-share the dashboard.
5. Update the owner column above.
