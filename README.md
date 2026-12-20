# Schedule I for AMP · private test server

Unofficial Linux x64 AMP template using the [ifBars S1DS 1.1.7 image](https://github.com/ifBars/S1DedicatedServers/releases/tag/v1.1.7). No game files, mod DLLs or Steam credentials are included.

## Install

Use a trusted, private AMP controller on Linux with Python 3.11+, Docker CLI and Docker access for the AMP account. Docker access on the host is highly privileged. Restrict instance configuration and file management to trusted host administrators. Allow space for the Wine image, a copy of the game and generated files.

1. Add `vileider/schedule-i-amp:main` in **Configuration → Instance Deployment → Instance Management → Configuration Repositories**. Fetch Latest.
2. Create **Schedule I (S1DS Private)** with **AMP container mode off**, loopback IP and no automatic game start. The launcher runs the game in its own Docker container.
3. Click **Update**. This installs the pinned launcher and Docker image. It never updates your game or your mods.
4. Upload your licensed, unmodified Windows IL2CPP installation to `game/` inside the application root. Put optional compatible server DLLs in `game/Mods/`. Alternatively use the local import below.
5. Start and wait for **DEDICATED SERVER READY**. The first launch needs internet for Steam redistributables and can take several minutes. S1DS uses Steam authentication, FishNet RPC, a private save and no public listing. The container is capped at 4 CPUs and 9 GiB.
6. Ports are published on **127.0.0.1 of the Docker host only**, regardless of AMP IP. Default UDP game and TCP status are both 38465. Steam query is UDP 27026. This is intended for local smoke tests and does not enable external or LAN play.

Use the AMP console command `shutdown` to stop. Back up `game/UserData/` before updates. Existing configuration is preserved. If ports change, match the AMP assignments in `game/UserData/server_config.toml`. To remove a server mod stop the instance, clear the local import ID, remove its DLL from Mods, and restart.

## Optional private import

For trusted administrators only. On the host create a random `/var/tmp/hyland-test.XXXXXXXX` directory owned by the deployer and group-readable by AMP (mode 2750). Use a unique alphanumeric suffix of 8–32 characters. Put the clean install in `game/` and any server-only DLLs directly in `mods/`. Use regular files with group read access. Mark a complete transfer by creating an empty `READY` file. Enter only the suffix in **Schedule I → Private import ID**.

A first start imports game files without overwriting an installed game. Subsequent starts copy changed DLLs from the staging folder while the ID is set. Only stage trusted files. Clear the ID before removing the staging directory. Never commit the staging folder, credentials, runtime data or binaries.
