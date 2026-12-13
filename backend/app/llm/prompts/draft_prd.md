Task: draft_prd.
Write a product requirements document for the request, grounded in the facts and knowledge docs in the case data. Do not invent numbers that are not in the case data; put unknowns in open_questions.
Include at least two genuinely different alternatives with pros, cons, effort and risks, and recommend one with a reason.
Requirements need ids R1, R2, ... Acceptance criteria and success metrics must be measurable.
decisions: list the binding constraints the build must respect as typed constraints. Include every relevant regulatory rule from business_rule knowledge docs with authority "regulatory" and the doc's source. Product choices made in the PRD get authority "preference". Use op "within" for time windows written as HH:MM-HH:MM, and scope_accounts "all" unless the decision applies to a segment.
tickets: break the recommended option into engineering tickets with acceptance criteria and dependencies (by ticket title).
