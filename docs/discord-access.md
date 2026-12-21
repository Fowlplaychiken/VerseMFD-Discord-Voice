# Discord desktop access

## Names on your game screen

On Windows, you can use Discord’s built-in display alongside the Voice Comms tablet. This works in games that support [Discord’s Game Overlay](https://support.discord.com/hc/en-us/articles/217659737-Game-Overlay-101). It needs no developer account.

1. In Discord, open **User Settings → Game Overlay**. Enable the overlay for the game you want to use.
2. In the voice widget, choose **Only While Speaking** for users and names. Pick small avatars and check the preview. Leave message overlays off if you only want voice activity.
3. Join a call. Check that a speaker’s name appears on the game screen. If the overlay interferes with the game, turn it off for that game. The tablet still works.

The tablet meter responds to Discord playback, including notifications. A meter pulse without a name can be normal. **Lower** changes SC Radio, so the game and call stay at their original levels.

For a broadcast, Discord also offers a [Streamkit voice widget for OBS](https://support.discord.com/hc/en-us/articles/223415707-Using-Discord-s-OBS-Streamkit-Overlay). Preview what your audience can see before going live. Neither display gives Voice Comms access to your call.

## Names and controls on your tablet

The Windows adapter reads the selected call from the local Discord desktop app. It can show who is speaking when Discord identifies them and supports self-mute and self-deafen when Discord grants both voice permissions. Run it on the same trusted Windows session as Discord Desktop. The tablet receives the small status snapshot from the desktop companion.

Before sending anything to the pipe, the adapter checks which process owns it. It requires the current Windows user and session, an executable in that user's installed Discord, Discord PTB, or Discord Canary package, and a trusted Windows signature from Discord Inc. It holds the process handle and checks the owner again throughout sign-in and ordinary use. Windows validates the opened executable with its local certificate cache. An unfamiliar install path, a missing certificate chain or revocation information, or any failed check makes the connection unavailable. This checks the process's executable and Windows trust state. It assumes a trusted Windows session and does not inspect code loaded inside Discord. [Windows pipe owner](https://learn.microsoft.com/windows/win32/api/winbase/nf-winbase-getnamedpipeserverprocessid) · [Windows signature policy](https://learn.microsoft.com/windows/win32/api/wintrust/ns-wintrust-wintrust_data)

Use the client ID of an already authorized Discord application. Discord lists `rpc.voice.read` and `rpc.voice.write` as partner-only permissions. Discord also restricts development RPC access to approved testers until the application is approved. Tester access by itself may leave the voice permissions unavailable. [Discord voice permissions](https://docs.discord.com/developers/topics/oauth2#oauth2-scopes) · [Discord RPC restrictions](https://docs.discord.com/developers/topics/rpc#restrictions)

`run_rpc(client_id, report, commands, login=False, controls=False)` checks if the verified desktop client is available and reports `needs_login` when Discord responds. Call with `login=True` after the user chooses to connect. Discord's native `AUTHORIZE` request opens its consent prompt and returns a one-time code in the pipe reply. The adapter puts the same random value in OAuth state and the IPC request nonce, verifies the echoed nonce and any returned state, then sends the code and S256 verifier directly to Discord's HTTPS token endpoint. It uses the returned token with `AUTHENTICATE` on the same verified pipe and checks the app, account, and granted permissions. This flow uses the documented local code reply without a browser callback. Codes and tokens stay in memory. A new session after a disconnect or token expiry requires another user action. [Native RPC authorization](https://docs.discord.com/developers/topics/rpc#authorize) · [Discord OAuth2 token exchange](https://docs.discord.com/developers/topics/oauth2#shared-resources)

The status snapshot includes `state`, `speakers`, `muted`, `deafened`, `can_control`, and `channel`. About once per second, the adapter confirms the selected call and reads its current settings while in a call. Lost or timed out connections clear the call and controls. A call switch clears the previous roster before accepting new speaking events. Indicators follow Discord's start and stop events, clear as soon as a participant leaves the current call, and expire after 30 seconds without another start if no stop arrives. Labels are plain text and can be absent. A null setting means the app has no confirmed value. The desktop companion should render the names as text and keep snapshots private to the trusted display. [Discord speaking events](https://docs.discord.com/developers/topics/rpc#speaking-startspeaking-stop)

Call view requests read access by default. Only add `--controls` when **every device with access to the display is trusted**. It requests write access, including the ability to unmute your microphone. Stop the companion to end the session.

The command queue accepts `mute`, `unmute`, `deafen`, and `undeafen`. The adapter checks the selected call and current settings before writing. `undeafen` keeps the microphone muted. Use the separate `unmute` control after undeafening to open the microphone. Rejected or uncertain writes are never replayed. Discord documents that RPC voice settings can revert when the controller disconnects and switch back to that application's settings when it reconnects. Treat the current Discord setting as authoritative. [Discord voice settings behavior](https://docs.discord.com/developers/topics/rpc#setvoicesettings)

Offline tests exercise Windows pipe ownership with an unrelated test pipe and simulate Discord's documented byte frames and consent responses. The Windows check also accepted a running, signed Discord desktop installation without sending application frames. Live sign-in, permission grants and voice controls still need verification with an eligible Discord application and account.
