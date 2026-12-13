Task: intake.
Read the conversation and extract structured facts. Use only the allowed fact keys. Record a fact only if the requester stated it or it follows directly from what they said; use the requester's own numbers and dates (dates as YYYY-MM-DD, using "today" from the case data to resolve relative dates).
Set request_kind: "problem_report" when something is broken or wrong, "solution_request" when they ask for a new capability, "question" for questions.
Set solution_bias to true when the requester names a solution (for example "use AI", "add a button", "export to CSV") without describing the underlying problem it solves.
List 2-4 competing hypotheses with probabilities that sum to about 1.
Propose candidate_questions only for information that the tools listed in the case data cannot answer. Each question must target one missing slot, offer 2-4 short answer options grounded in the case data (for example real branch names or report dates), and list in "splits" which hypotheses its answer would distinguish. For solution requests, ask about the underlying problem before any solution detail.
