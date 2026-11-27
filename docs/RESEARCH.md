# How the protocol was recovered

The goal was interoperability: configure a controller I own from the operating system I use.
Nothing from Flydigi is redistributed here, and no Flydigi code was copied into vader-linux.
The protocol facts in [PROTOCOL.md](PROTOCOL.md) were re-implemented from scratch.

## Source

Flydigi Space Station **4.2.3.1**, the official Windows installer from Flydigi's CDN
(`Flydigi Space Station_setup_4.2.3.1.exe`, SHA-256
`2569BC582AC2250362C020A17492BF54B5865E07B3E49D6B8B41E6991C794301`, matching the winget manifest).
The installer was never run.

## Steps

1. **Inno Setup 6.7.0.** innoextract 1.9 (and its current source) stops at 6.4, so the single
   solid LZMA chunk (marker `zlb\x1a`) was located and decompressed directly with Python's
   `lzma` module (raw LZMA1, 5-byte property header). Result: one 691 MB stream holding all files.
2. **.NET single-file bundle.** The 200 MB main executable is a .NET apphost bundle (bundle
   signature `8b1202b9…`, format 6). Its manifest gives the offset of every bundled assembly,
   including `Flydigi.ControllerSdk.dll`, `Flydigi.Basic.dll`, `Flydigi.Hid.dll`,
   `Flydigi.SharedResources.dll` and `SpaceStationService.dll`.
3. **Undoing Inno's call-instruction filter.** The first decompile failed on ~350 of 542 types
   with `BadImageFormatException: Value is too large`, and the bad method RVAs all had `E8`/`E9`
   as their low byte. Inno Setup rewrites every `E8`/`E9 xx xx xx (00|FF)` pattern in executables
   before compressing them (relative → absolute address, high byte flipped when bit 23 is set,
   64 KiB blocks, offsets counted from the start of the file). In a .NET file those bytes are data,
   so the raw stream is corrupt until the transform is reversed. With the filter undone (base
   offset 0 = start of the apphost), every method body in every assembly validated.
4. **Decompiling.** ILSpy 9.1 then decompiled the SDK cleanly (~21 k lines). The Vader 5 Pro is
   device code `f5` (type 130) and uses the `NewXInput` command classes, which give the packet
   layouts, the reply parsing and the profile blob offsets.
5. **Cross-check.** The framing agrees byte-for-byte with packets that
   [flydigi-vader5](https://github.com/BANANASJIM/flydigi-vader5) sends on real hardware
   (`5a a5 01 02 03`, `5a a5 a1 02 a3`, the `11 07` test-mode packet).

## Prior work

* [flydigi-vader5](https://github.com/BANANASJIM/flydigi-vader5): input reports, IMU stream,
  test mode and rumble for the Vader 5 Pro.
* [flydigictl](https://github.com/pipe01/flydigictl): Vader 3 Pro configuration over the older
  15-byte protocol.
* [vader3](https://github.com/ahungry/vader3): early Vader 3 protocol notes.
* [Deadband](https://github.com/broroeror/gamesir-linux-tools): the GameSir equivalent of this
  project and the inspiration for it.
