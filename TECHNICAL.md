# How the patch works

Technical notes for anyone curious, or modding the same files. For what the patch
does and how to use it, see the [README](README.md).

The file formats were worked out from the game's own files, without source code or
official documentation. Field names are descriptive, not official, and anything
that is a deduction rather than something checked is marked *(inferred)*.

## 1. The sound chain

The game uses Unreal Engine 2 era packages, with FMOD Ex for audio. Taking the
Ammo Bandito's greeting as an example:

```
Actor (Vending_Ammo_Education) raises the event "Interacting"
 └ EventResponse  Vending_AmmoInteracting_VendingWide      in the level (.bsm),
    │                                                      if on the master list (.U)
    └ SoundEffectSpecification  vo_machines_bandito_enter  in the level (.bsm)
       ├ EventName  .../VO/vo_machines_bandito_enter       Machines_Objects.fev
       └ Prefix     VO_Band_use                            LocalizedPrefixMap.pmp
          └ a sample in Bio2_DX_Common_SPC_Stream.fsb
```

A response is matched on event name, source class (subclasses count) and static
mesh, and has a list of the levels it applies to.

There were five separate faults along this chain:

| # | Fault | File |
|---|---|---|
| 1 | The voice groups the campaign asks for don't exist | `LocalizedPrefixMap.pmp` |
| 2 | Some Bandito responses aren't on the master list | `IGSoundEffectsSubsystem.U` |
| 3 | The Bandito's greeting can't play while the menu pauses the game | `Machines_Objects.fev` |
| 4 | Only one machine can hum at a time | `Machines_Objects.fev` |
| 5 | The Bandito's hum is disabled and names a class that doesn't exist | seven `.bsm` levels |

All integers below are little-endian.

## 2. Prefix map (`.pmp`)

A flat run of records sorted by name, with no file header:

```
u32  name length, then the name (no terminator)
u32  bank type    \ together these identify an .fsb sound bank
u32  bank number  /
u32  duration of the first sample, in milliseconds
u32  variant count, then for each: u32 variant number, u32 sample index in the bank
```

Checked against the sample names in the sound banks, this reading matches 6,525 of
6,526 samples. Samples without a number use variant numbers from `0x70000000`.

A working group such as `weap_bult_impact` is one record with three variants. The
vending lines are in bank (1, 12), and all 1,374 records for type 1 banks hold a
single sample. So `vo_vend_idle_01`, `_02` and `_03` exist, but `vo_vend_idle`,
which is what campaign levels request, does not. The build tool probably never
grouped names in that type of bank *(inferred)*. DLC levels mostly avoid the problem
by naming the numbered lines directly.

The patch builds the seven missing groups from the numbered records. For example:

```
vo_vend_idle   type 1, bank 12, 16013 ms, variants (1,121) (2,122) (3,123)
```

## 3. Package container (`.U` and `.bsm`)

```
0x00  header, 64 bytes
0x40  u32 chunk count, then one u32 file offset per chunk
      chunks: u32 packed size, u32 unpacked size, zlib data (32 KB unpacked)
```

Header fields used here:

| Offset | Field |
|---|---|
| 0 | magic `0x9E2A83C1` |
| 4 | u16 version (143), u16 licensee version (59) |
| 12, 16 | name count, name table offset |
| 20, 24 | export count, export table offset |
| 28, 32 | import count, import table offset |

Offsets refer to the **uncompressed** file including its 64-byte header, so offset N
is byte N - 64 of the unpacked chunks. The tables come after the object data, in the
order names, imports, exports.

Many integers are Unreal "compact indexes". The first byte has a sign bit, a
continue bit and 6 bits of value. Each later byte has a continue bit and 7 bits.

Objects hold a list of properties ending with the name `None`. Each property is a
name, an info byte (low 4 bits: type, next 3 bits: size code, top bit: the value of
a boolean), sometimes an explicit size, then the value.

## 4. Master list (`IGSoundEffectsSubsystem.U`)

The `SoundEffectsSubsystem` object has an `EventResponse` array of 7,267 names, and
only responses named there are loaded *(inferred, and consistent with in-game
results)*. DLC levels contain 7,267 responses. Campaign levels contain 6,296, of
which 167 have names that aren't on the list, including the four needed here.

Adding to the array would move other objects. But the array stores indexes into the
name table, so renaming a string changes the list without touching the array:

| Reused slot | New name | Purpose |
|---|---|---|
| `AccordianGateCollided` | `Vending_AmmoInteracting_VendingWide` | greeting |
| `AccordianGateWeaponImpacted` | `Vending_AmmoWaiting_VendingWide` | goodbye |
| `BalloonsWeaponImpacted` | `Vending_AmmoAlive_VendingWide` | hum |
| `CrateBox_ContainerCollided` | `Vending_AmmoAlive_VendingWide_sweetener` | hum, extra layer |

The four old names are disabled in all 18 full levels (every level file except the
6 KB `Entry.bsm` stub, which wasn't checked) and aren't used anywhere else in the
package.

The name table grows by 76 bytes. Only the import and export tables come after it,
so the two header offsets pointing to them are the only other change.

## 5. Sound events (`Machines_Objects.fev`)

FMOD event file, `FEV1`, version `0x3B0000`. Offsets are from the end of the event's
name, including its terminating zero:

| Offset | Field | Change |
|---|---|---|
| +92 | sound cone: 360, 360, 1.0 (floats) | none, checked as a landmark |
| +104 | maximum simultaneous playbacks | 1 to 4, for the hum and its extra layer |
| +224 | user property count, then the properties | 0 to 2, for the Bandito's greeting |

**Pause flags.** Opening a vending machine pauses the game. The other vending lines
that play while the menu is open have two user properties, `MinorPauseException` and
`AllowPlayDuringMinorPause`, and both names appear in the game's executable. The
Bandito's greeting has neither, so they are copied from
`vo_machines_bandito_noMoney`. This adds 70 bytes.

**Playback limit.** This field was identified from its values across the file:
one-off doors and switches use 1, impact sounds use 3, and other humming machines
use 5. The vending hum used 1, so a second machine starting up silenced the first.

**Header.** The integers at offsets 8 and 12 grow with the amount of content in all
30 of the game's event files, so they look like memory pool sizes *(inferred)*. Both
are raised by 17 KB as headroom.

## 6. Levels (`.bsm`)

The two hum responses in each level are changed like this:

| Property | Before | After |
|---|---|---|
| `FilteredState` | 0 | 1 |
| `SourceClassName` | `Vending_Ammo` | `Vending_Ammo_Common` |
| `SourceClass` | absent | `Machines.Vending_Ammo_Common` |
| `LevelContext` | 8 levels | this level only |
| `bFilteredBySeekfreeBake` | True | removed |

There is no `Vending_Ammo` class, so the level build presumably couldn't resolve it
and stripped the response *(inferred)*.

Name and object indexes differ in every level, so the new values are copied from a
working response in the same file, `Vending_Ammo_CommonWeaponImpacted`.

Shortening `LevelContext` makes room for the class reference. The object shrinks
from 176 bytes to about 133 (for the main hum), so it is overwritten in place. Its
size in the export table still takes two bytes, so nothing else moves. Only 2 to 4
of roughly 3,500 chunks per level are recompressed.

## 7. Checks

- **Checksums.** Files must match a known SHA-256 before patching, and the result
  must match another before it is written. For packages this covers the uncompressed
  content, because zlib versions can compress the same data differently. Unchanged
  chunks keep their original compressed bytes.
- **Structure.** Each patch also checks the layout it relies on, such as the exact
  order of properties or the value of a neighbouring field, and stops if it differs.
- **Writing.** Data goes to a temporary file, is flushed to disk, then replaces the
  target with `os.replace`. If a step fails, files already changed are restored.
