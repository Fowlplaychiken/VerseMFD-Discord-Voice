# Windows portable companion

Extract the ZIP on Windows 10 or Windows 11 x64 and open **START HERE.html**. The folder includes the Windows companion, **Voice Comms.vmfd** and an offline guide. For a first install, use **Add-ons → Add from a file** in VerseMFD. To update, stop the companion and replace only its extracted Windows folder. Keep your current panel and page layout. [Python’s Windows runtime support](https://docs.python.org/3.15/using/windows.html#the-embeddable-package)

| Open this file | What happens |
| --- | --- |
| **Start VerseMFD and Voice Comms.cmd** | Connects to your running panel or opens the Microsoft Store app once and waits up to 15 seconds for the panel. |
| **Start Voice Comms.cmd** | Connects only if VerseMFD and the panel are running. |
| **Stop Voice Comms.cmd** | Stops the companion and leaves VerseMFD open. |

Both start options use the local Windows audio meter. Neither signs you in to Discord. Quit VerseMFD to end the session. Nothing starts with Windows. If the panel is disabled, review it under **Add-ons → Modules** before starting again. The combined launcher uses the registered Store app identity. It ignores program paths in link files.

For console output and the optional Discord authorization flow, open PowerShell in the extracted `Voice Comms` folder. Use the app ID that belongs to your registered Discord application. [Discord authorization](discord-access.md)

```powershell
.\runtime\python.exe -B .\launch.py --check
.\runtime\python.exe -B .\launch.py --voice CLIENT_ID --login
```

Substitute the app's numeric ID for `CLIENT_ID`. The command opens a read-only call view after approval. Add `--controls` to the login command to request microphone and deafen control as well. Anyone able to use the panel could then unmute you. Only enable it on trusted displays.

If the companion cannot connect, check that the Store version of VerseMFD is open and **Voice Comms** is running under Add-ons. The module and the companion must be on the same PC. If you stopped VerseMFD, start the companion again when it reopens.

## Optional read-only shortcut

Only a publisher with an application approved by Discord for `rpc.voice.read` should add `--approved-voice-app-id ID` to the build command. Use its public numeric application ID. This creates **Connect Discord speakers.cmd**. An ID alone does not grant access. The normal ZIP omits this shortcut.

Stop the meter before opening the shortcut. It opens VerseMFD if needed, then requests read-only access in Discord. Confirm the app and permissions before allowing access. All paired displays can show names. The shortcut never requests control of your microphone or deafen settings. If you decline or lose access, stop the companion and use the standard audio launcher. A new call session after disconnect requires a fresh connection.

## Build from verified local inputs

The builder uses the Python standard library and works offline with Python 3.11 or later. Obtain the pinned inputs first and keep them outside the source checkout. The Windows runtime is the standard 64-bit embeddable ZIP, with its original `._pth`, runtime catalog, binaries and license. The pure Python wheel is stored intact. The bootstrap resolves both paths relative to the companion folder, so the extracted companion does not require an installed interpreter, online package manager or system setting changes.

| Input | SHA-256 |
| --- | --- |
| `python-3.15.3-embed-amd64.zip` | `7a81e95e5d28752c0a22b3eb6511738ce22749c78d58785bcd41678477b1be50` |
| `python-3.15.3-embed-amd64.zip.sigstore` | `3afd6f5882dbeb6525afe99125890a2667c6e4f4f974d6b2c26448fbd0d8854d` |
| `websockets-16.1.1-py3-none-any.whl` | `6abbd3e82c731c8e531714466acd5d87b5e88ac3243465337ba71d68e23ae7e3` |

The Python release ZIP was verified with the Python.org Sigstore bundle and the listed Python 3.15 release identity. To repeat that check, use a Sigstore verifier prepared separately from the companion in the folder containing the ZIP and its bundle. The wheel pin matches the PyPI entry for `py3-none-any`. Each build checks both archive hashes before reading their contents. [Python 3.15.3 release files](https://www.python.org/downloads/release/python-3153/) · [Python.org Sigstore instructions](https://www.python.org/downloads/metadata/sigstore/) · [websockets 16.1.1 release files](https://pypi.org/project/websockets/16.1.1/#files)

```powershell
python -m sigstore verify identity --offline `
  --bundle .\python-3.15.3-embed-amd64.zip.sigstore `
  --cert-identity hugo@python.org `
  --cert-oidc-issuer https://github.com/login/oauth `
  .\python-3.15.3-embed-amd64.zip
```

From the repository checkout, point the builder at both local inputs and a new output path. The command prints the finished ZIP's SHA-256. Run the offline builder tests with `py -3.11 -B -m unittest discover -s tests -p test_build.py`.

```powershell
py -3.11 -B build.py `
  --python-zip 'C:\staging\python-3.15.3-embed-amd64.zip' `
  --websockets-wheel 'C:\staging\websockets-16.1.1-py3-none-any.whl' `
  --output 'C:\staging\Voice-Comms-Windows-x64.zip'
```
## Assemble the panel

The bundle builder includes the same MIT panel that `python package_module.py` exports on its own. The companion recognizes the [Marketplace panel](https://mfd.verseguide.com/#/marketplace/modules?open=voice-comms-4x81p) and the bundled copy. Both need the Windows companion. The panel and companion have independent version numbers. Keep just one copy running.

For the registered publisher, build the Marketplace copy separately with `python package_module.py --market-author HANDLE --market-id voice-comms-4x81p --out dist/marketplace`. The exporter updates the module ID, value bindings and button targets together. The panel ID stays the same. Only submit the matching module after checking the preview and its connection.
