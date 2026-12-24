---
version: "0.1.1"
level: copilot
processes:
  design: pair
  implementation: copilot
  testing: copilot
  documentation: copilot
  review: pair
  deployment: copilot
---

This format is based on [AI-DECLARATION.md](https://ai-declaration.md/en/0.1.1).

## Notes

- The AI is Claude (Anthropic), used through Claude Code. Commits it worked on carry the line
  `Co-Authored-By: Claude ...`.
- **Design:** the maintainer sets the goals and takes the decisions; Claude proposes and works them out.
- **Implementation and documentation:** Claude writes most of the code and text, this file included,
  at the maintainer's direction.
- **Testing:** Claude writes the automated tests and runs the tests on the Pi. The maintainer connects
  the hardware and compares the results with the network server.
- **Deployment:** Claude installs on the maintainer's Pi. The maintainer commits, pushes and publishes;
  Claude does not.
- Not covered: the submodule RadioLib and files taken over unchanged, such as `LICENSE`.
- The results have not been exhaustively validated. The READMEs list what was tested and what was not.
