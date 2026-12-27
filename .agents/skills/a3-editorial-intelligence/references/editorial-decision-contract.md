# Editorial decision contract

The internal package uses `a3-editorial-decision/v1`. Its authoritative structure is [the JSON Schema](../assets/editorial-decision.schema.json). Copy the [draft template](../assets/editorial-decision-template.json). Times are nonnegative seconds on the narration/output timeline. Windows are inclusive bounds for a decision, with start no later than end. Shot start/end are intended output times. Source duration and selected duration are in seconds at normal playback speed.

Use stable IDs for segments, events, shots and cues. An event refers to its segment. A cut event identifies the boundary entering the shot. Camera events reference a shot and, when movement is requested, an audio event. Focus coordinates are normalized source coordinates only when supported by visual evidence. Record precise evidence references and timing confidence. A null focus means no verified point is supplied.

DRAFT may omit unavailable inputs. READY requires source identities, approved dialogue and duration, six ordered feasible shots covering the narration, five justified transitions, valid references and complete caption decisions. BLOCKED records a material conflict or missing input. The optional local validator checks structural and cross-field constraints. It cannot establish semantic truth, actual visual fit or authorization.

This is not the worker render manifest. The execution skill must translate it after checking actual frame feasibility and technical limits.

Run the optional validator with Python after installing scripts/requirements.txt in an isolated environment. Use python scripts/validate_decision.py path/to/decision.json from the skill folder. The reference fixture in evaluation is an offline adaptation for contract qualification only.
