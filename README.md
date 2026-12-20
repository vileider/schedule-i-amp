# Schedule I for AMP · private test server

Unofficial Linux x64 AMP template using the [ifBars S1DS 1.1.7 image](https://github.com/ifBars/S1DedicatedServers/releases/tag/v1.1.7). No game files, mod DLLs or Steam credentials are included.

## Install

Use a trusted, private AMP controller on Linux with Python 3.11+, Docker CLI and Docker access for the AMP account. Docker access on the host is highly privileged. Restrict instance configuration and file management to trusted host administrators. Allow space for the Wine image, a copy of the game and generated files.

1. Add `vileider/schedule-i-amp:main` in **Configuration → Instance Deployment → Instance Management → Configuration Repositories**. Fetch Latest.
2. Create **Schedule I (S1DS Private)** with **AMP container mode off**, loopback IP and no automatic game start. The launcher runs the game in its own Docker container.
3. Click **Update**. This installs the pinned launcher and Docker image. It never updates your game or your mods.
4. Upload your licensed, unmodified Windows IL2CPP installation to `game/` inside the application root. Put optional compatible server DLLs in `game/Mods/`. Alternatively use the local import below.
5. Start and wait for **DEDICATED SERVER READY**. The first launch needs internet for Steam redistributables and can take several minutes. S1DS uses Steam authentication, FishNet RPC, a private save and no public listing. The container is capped at 4 CPUs and 9 GiB.
6. Ports are published on **127.0.0.1 of the Docker host by default**, regardless of AMP IP. Default UDP game and TCP status are both 38465. Steam query is UDP 27026. LAN access is opt-in as described below.

Use the AMP console command `shutdown` to stop. Back up `game/UserData/` before updates. Existing configuration is preserved. If ports change, match the AMP assignments in `game/UserData/server_config.toml`. To remove a server mod stop the instance, clear the local import ID, remove its DLL from Mods, and restart.

## Optional private import

For trusted administrators only. On the host create a random `/var/tmp/hyland-test.XXXXXXXX` directory owned by the deployer and group-readable by AMP (mode 2750). Use a unique alphanumeric suffix of 8–32 characters. Put the clean install in `game/` and any server-only DLLs directly in `mods/`. Use regular files with group read access. Mark a complete transfer by creating an empty `READY` file. Enter only the suffix in **Schedule I → Private import ID**.

A first start imports game files without overwriting an installed game. Subsequent starts copy changed DLLs from the staging folder while the ID is set. Only stage trusted files. Clear the ID before removing the staging directory. Never commit the staging folder, credentials, runtime data or binaries.

### Optional LAN binding

By default the launcher publishes the three ports on loopback only. To opt in, place a regular ASCII file named `lan-ip` in the private staging directory next to `READY`. Its only content must be one RFC 1918 IPv4 address assigned to the host. Restart the application for changes to take effect. Remove the file and restart to return to loopback only. Do not use a public-facing interface or forward these ports. The launcher does not restrict source addresses or add a password. Anyone able to reach the ports can attempt a Steam-authenticated connection. The instance dashboard may continue to show the loopback address.

### Optional memory limit

The default container limit is 9 GiB. To change one instance, place the desired whole number of GiB (4 through 12) in an ASCII file called `memory-gib` beside its `READY` file. Restart the game and verify the cgroup v2 memory limit in the console. The limit does not reserve memory on the host.

### Managed multiplayer add-ons

To synchronize additional DLLs, put an optional `addons.json` alongside `READY`. Its `files` object maps paths such as `Mods/Example.dll`, `Plugins/Example.dll` and `UserLibs/Library.dll` to lowercase SHA-256 digests. Store the corresponding files under `objects/<digest>` and replace the JSON last. The optional `loader` field selects the pinned MelonLoader 0.7.3 x64 ZIP by SHA-256 in the same store. Keep the import ID active while using it. Only a trusted administrator should write to this store.

The launcher saves UserData and affected add-ons in a private before-addons folder before each pack change. It refuses to replace unrelated files and local changes. To retire an add-on, remove its entry and restart. Use an empty files object to retire all managed add-ons. Backups are retained until manually archived or removed by the administrator. Test with a copy of the save before removing mods that introduce persistent world objects.
