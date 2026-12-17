# BioShock 2 vending machine sound fix

> **Disclaimer:** this was wholly developed with Claude, Anthropic's AI
> assistant. Mistakes could have been made, so use it with caution. I'm sharing
> it because I thought it was useful.

Restores the missing vending machine sounds in the original 2010 release of
BioShock 2 on PC (Steam app 8850).

In the main campaign, the Circus of Values and Ammo Bandito machines are
mostly silent, although their recordings ship with the game. This fix makes the
game play them. It contains none of the game's files or audio: the patcher
edits your own copy.

**Not for BioShock 2 Remastered AKA Legacy**, which is a different game.

## What it restores

| | Circus of Values | Ammo Bandito |
|---|---|---|
| Idle chatter nearby | yes | yes |
| Greeting when you open the menu | yes | yes |
| "Can't afford it" lines | yes | yes |
| Line when you close the menu | yes (reuses an idle line) | yes |
| Background hum | no longer cut off by other machines | yes |

## Install

You need Python 3.8 or newer and about 400 MB of free space.

1. Close the game.
2. In this folder, run `python3 patch.py` (on Windows, `py patch.py`).
3. Check the game folder it shows, then answer `y`.

If it can't find the game:

    python3 patch.py --game "/path/to/steamapps/common/BioShock 2"

To leave the large level files alone and go without the Bandito's hum, add
`--no-hum`.

To see what is installed, run `python3 patch.py status`.

## Uninstall

    python3 patch.py uninstall

Originals are kept in `vending-fix-backup` inside the game folder. Verifying the
game files in Steam also removes the fix. If Steam ever does that on its own,
run the patcher again.

## Safety

- Files are only changed if they match the exact version this was made for.
  Anything else, including files changed by other mods, stops the patcher
  before it touches anything.
- Each patched file is checked before it replaces the original. If a step
  fails, the files already changed are put back.

## Testing so far

Played on Linux with Proton, in Ryan Amusements: the Circus voice and the
Bandito's greeting, goodbye and hum all work.

Not confirmed in-game: the Bandito's idle chatter, the other levels, Windows, the DLC with the fix installed,
and `--no-hum`. If a level won't load, uninstall and please report which one.

## What was wrong

1. **Missing voice groups** (`LocalizedPrefixMap.pmp`). Levels ask for a group
   such as `vo_vend_idle`, but the index only lists `vo_vend_idle_01`, `_02` and
   `_03` separately. The seven missing groups are added.
2. **Mismatched names** (`IGSoundEffectsSubsystem.U`). The game only loads sound
   responses on a master list. It has the DLC's names for the Bandito's
   responses, not the campaign's. Four entries that are disabled in every
   level are renamed to the missing ones.
3. **Greeting blocked by the menu** (`Machines_Objects.fev`). Opening a machine
   pauses the game, and the Bandito's greeting lacked the two flags that let a
   sound play then.
4. **One hum at a time** (`Machines_Objects.fev`). The hum was limited to one
   machine, so neighbours cut each other off. The limit is now four.
5. **Hum disabled** (seven level files). The Bandito's hum pointed at a machine
   class that doesn't exist and was switched off when the levels were built. It
   now points at the real one.

For the file formats and the details, see [TECHNICAL.md](TECHNICAL.md).

Unofficial, and not affiliated with 2K. Use at your own risk.

## Licence

[CC0 1.0](LICENSE): public domain, so do whatever you like with it, no credit
needed. This covers the patcher only, not BioShock 2 or any of its files.
