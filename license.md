# Licence

This repository is part of [Things Mapper](https://github.com/pe1mew/Things-Mapper) and has the same
licence: the **GNU General Public License, version 3 only** (SPDX: `GPL-3.0-only`), with the additional
permission below. The full text is in [LICENSE](LICENSE).

Copyright (c) 2026 Remko Welling (PE1MEW).

There is no warranty, see sections 15 and 16 of the licence.

## Additional permission (GPLv3 section 7)

The text is that of the
[main repository](https://github.com/pe1mew/Things-Mapper/blob/main/license.md), where the reasons are
given too. The material from ttnmapper-android-v3 that it mentions is not in this repository.

> **Additional permission under GNU GPL version 3 section 7**
>
> As copyright holders of Things Mapper we grant the following additional
> permissions:
>
> **(a) Store and platform libraries.** You may combine Things Mapper with
> libraries that are published by the vendor of an operating system or of an
> application store for use by applications on that platform — for example
> Google Play services and the Google Play Billing Library — and convey the
> combination, even though those libraries are not available under
> GPL-compatible terms. This permission does not extend to advertising,
> analytics, tracking or crash-reporting libraries.
>
> **(b) Application stores.** You may convey Things Mapper in object code form
> through application stores whose terms of service impose restrictions on
> recipients that the GPL would otherwise not allow (for example the Apple
> App Store), provided that the Corresponding Source is available to
> everyone under the terms of this licence, free of charge.
>
> The libraries in (a) remain under their own terms; these permissions grant
> no rights to them. When you convey a copy of Things Mapper you may, at your
> option, remove these additional permissions from that copy (GPLv3 section
> 7). These permissions apply to the parts of Things Mapper of which we are
> the copyright holders. They do not apply to material taken from
> ttnmapper-android-v3 — the excerpts in the evaluation document and the
> recorded test messages in the test-only directory
> `testing/upstream-fixtures/` — which is used under the plain GPL-3.0 and is
> never part of a distributed application.

## Other people's work

| Component | Copyright | Licence | Here |
|---|---|---|---|
| [RadioLib](https://github.com/jgromes/RadioLib) | Jan Gromeš | MIT | Submodule, linked into the node program for the HAT |
| [JSON for Modern C++](https://github.com/nlohmann/json) | Niels Lohmann | MIT | From Debian, compiled into the same program |
| lgpio, pyserial, GTK, PyGObject, labwc | Their authors | Free licences, see the packages | From Raspberry Pi OS, not included |
| Manuals and tools of Dragino, Quectel, Microchip, Ronoth and the maker of the PiUPS+ | Their makers | Not free to publish | Not included; the `vendor` folders are ignored by Git |

`preliminary/gnss-demo/gnssGUI.c` names Dragino as its author. Its origin is being checked, and until
then no licence is stated for that file. Nothing in `pi/` uses it; the kiosk only starts it as a separate
program.

## Names

"Raspberry Pi" is a trademark of Raspberry Pi Ltd; "The Things Network" of The Things Industries B.V.
Dragino, LoStik and PiUPS+ are names of their makers. This project is not affiliated with any of them.
