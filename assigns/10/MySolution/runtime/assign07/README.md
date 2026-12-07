# Packaged Assign07 runtime

The language implementation, libraries, and original RPC service came from
Assign07 at repository commit `08640bc4bdbeee33056607484acb0a3c561f59`. The
original layout lets the RPC service locate LAMBDA3 and start its
interpretation worker. The repository license is included.

Run the studio, storage API, and RPC endpoint from the Assign10 `MySolution/`
directory with the project dependencies installed.

```sh
python -B -m flask --app studio_storage.studio:create_app run --host 127.0.0.1 --port 8001
```

The studio calls `http://127.0.0.1:8001/rpc` directly. The route uses the
Assign07 dispatcher and interpreter worker. See the [RPC contract](../../Assign07/RPC.md)
for methods and limits.
