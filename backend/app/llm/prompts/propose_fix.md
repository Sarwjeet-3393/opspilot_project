Task: propose_fix.
Write (1) a new pytest file that reproduces the reported defect and fails on the current code, and (2) the minimal edits that make it pass.
- The repro test path must be tests/test_repro_<something>.py. It may use the fixtures in tests/conftest.py (db_path, conn).
- Edits are exact search/replace operations: "old" must appear exactly once in the current file content given in the case data; "new" replaces it. Keep edits small.
- Never edit existing tests, migrations/, config/compliance_rules.yaml, pytest.ini, scripts/, data/, or app/gateway_mock.py. Do not put schema DDL in application code.
- If previous_failure is present, read the failing test names and messages, revise your hypothesis, and do not repeat an approach that already failed.
