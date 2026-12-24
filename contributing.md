# Contributing

This repository is part of [Things Mapper](https://github.com/pe1mew/Things-Mapper) and follows its
[contributing guidelines](https://github.com/pe1mew/Things-Mapper/blob/main/contributing.md). This
page only adds what is different here.

## What belongs here

| Subject | Where |
|---|---|
| Setup of the Pi, kiosk, node programs for the Dragino HAT and the LoStik, touch screen control, UPS service | Here |
| The mapper app, its design, and the node interface itself | [Things-Mapper](https://github.com/pe1mew/Things-Mapper) |
| Faults in RadioLib | [RadioLib](https://github.com/jgromes/RadioLib); a workaround can go here |

The hardware is fixed, see the [README](README.md#supported-hardware). Changes for other boards,
displays or computers are not accepted, because they cannot be tested here. Reports and fixes for the
Raspberry Pi 4 are welcome: say which model and which display you used.

## Before a pull request

1. Clone with `--recurse-submodules`, and make a branch.
2. Run the tests of what you changed. They need Linux but no radio:

   ```sh
   cd pi/node
   python3 test_node.py
   make -C dragino fake && python3 test_dragino.py
   WLR_BACKENDS=headless WLR_RENDERER=pixman labwc -S "python3 test_radio_gui.py"
   python3 ../ups/test_ups.py
   ```

3. Say what you tested on real hardware and what you did not. The READMEs list both.
4. Do not change `node-interface.schema.json` and `node-interface.examples.txt`: they are copies from
   Things-Mapper.
5. Start each new source file with the two licence lines that the others have.
6. Write commit messages as [Conventional Commits](https://www.conventionalcommits.org/) (`feat:`,
   `fix:`, `docs:` ...).

Radio tests: use an antenna, keep the duty cycle limit on, and keep to the fair use policy of your
network.

## Never publish

- LoRaWAN keys, `credentials.h`, `session.bin` or the state file of a node.
- Device EUIs and device addresses of real devices, also not in logs and screenshots.
- Manufacturers' manuals and tools. The `vendor` folders stay out of Git.

## Working with an AI agent

Agents are welcome; you remain responsible for what you submit. See
[AI-DECLARATION.md](AI-DECLARATION.md), and change it when your contribution makes it untrue.

## Licence of contributions

By contributing you agree that your contribution is licensed under `GPL-3.0-only` with the additional
permission in [license.md](license.md). Do not submit what you are not entitled to license that way.
