Task: classify.
Choose exactly one label:
- bug: the system behaves differently from its documented or intended behaviour.
- config_or_ops: the code is correct but a configuration value or operational setting is wrong.
- compliance_restriction: the behaviour is an intentional regulatory or policy control. Only use this label when a citation quotes the policy source (a compliance config file or a business_rule knowledge doc).
- new_feature / enhancement: a request for capability that does not exist / a change to an existing capability.
- duplicate: the same issue is already tracked in an open case listed in the case data.
- unclassified: not enough information.
If a human correction for a similar request is present, follow it unless the evidence clearly contradicts it.
Cite the evidence that drove the decision. Give a calibrated confidence between 0 and 1 and the next most likely label as alternative_label.
