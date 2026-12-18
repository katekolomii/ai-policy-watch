# Ideas we are keeping for later

Nothing here is being built yet. These are ideas we liked and want to keep in one place. When one moves forward,
move it into an issue and delete it here.

## Uses of the tracker

1. **Policy library and copy tracking.** Collect adopted AI policies, compare them clause by clause, and trace
   which model policy each one copied (GovAI Coalition, state templates, other cities).
2. **Vendor tracker.** Follow how specific products spread across governments, such as Copilot, ChatGPT
   Enterprise, Axon Draft One, Flock cameras and benefits chatbots. Note who adopted first, the price, and whether
   anyone stopped.
3. **Gap analysis.** Pair what governments do with the safeguards that should come with it. For example: places
   buying AI tools that never discuss data governance, accessibility, a public AI-use inventory or contract terms.
   This is the "what they are not discussing" question.
4. **Diffusion and timing studies.** Do neighbors copy each other? Do state laws change local behavior? Does a
   news event like a chatbot failure cause a spike in local discussion?
5. **A recurring local AI policy index,** published quarterly with maps. Useful for press, funders and the
   Beeck Center's visibility.
6. **Incident log.** Track local cases where an AI or automated system went wrong, and what governments said
   afterward.
7. **Ask the corpus, with citations.** For example: "What have Virginia counties said about AI in hiring?" For
   staff, students and partners. The SQLite full-text index (`db.py search`) is the first piece of this.
8. **Briefings for state legislators:** "Here is what localities in your district are doing on AI and data."
9. **Partner feeds** for groups like NACo, NLC, the state municipal leagues and NASCIO. A shared service that
   extends the Center's reach.
10. **Showing the Center's impact.** Log outreach, then watch whether a jurisdiction later adopts a policy or
    launches a service. Strong evidence for funders.

## Sources worth connecting later

- Procurement portals: other states' e-procurement systems and BidNet. (The procurement radar starts with the
  sources in `procurement_source.py`; these would widen it.)
- Budget documents and capital improvement plans.
- Job postings for CIO, chief data officer and AI roles (NEOGOV, governmentjobs.com).
- Government websites, checked for posted AI policies, AI-use inventories and accessibility statements.
- Meeting videos (YouTube, Granicus, Swagit), with our own transcripts where Hamlet does not reach.
- State registers and comment periods, plus regulations.gov.
- Local news.
- Records-request portals.
- More agenda platforms, after the seven in `agendas.py`:
  - **Diligent Community**, where many BoardDocs school boards are moving (Arlington Public Schools moved in
    August 2026). It has a public JSON list of meetings by date.
  - Municode Meetings, Laserfiche WebLink, CivicWeb, GovOS and Novus Agenda, each used by a few MD/VA governments.
- About 48 MD/VA government websites turn away automated requests (for example Gaithersburg, Fairfax City,
  Leesburg and Roanoke). We skip them. Asking the government or the vendor for access is the honest route.
- BoardDocs school boards. The reader is written, but every portal is switched off: BoardDocs' robots.txt asks
  crawlers other than search engines to stay away. Ask Diligent for permission before turning them on.
- Maryland's eMMA procurement portal and OpenGov Procurement both block automated access. Ask for a data feed.
