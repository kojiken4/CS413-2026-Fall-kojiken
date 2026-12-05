# Assign07 LAMBDA3 JSON-RPC

The local application serves the Assign07 service at `POST /rpc` on the
studio origin. The endpoint is public and takes no session, CSRF token,
account ID, or library record ID. It receives the source snapshot itself
and has no access to accounts or library records. It never runs code
emitted by the compiler.

## Transport and request schema

Use `Content-Type: application/json` and a UTF-8 body of at most 262,144
bytes. A different media type receives HTTP `415`, and an oversized body
receives `413`. These transport errors have empty bodies. JSON-RPC replies
use HTTP `200` with `application/json`. A request that produces no reply
receives `204` with an empty body.

A call is a JSON object with `jsonrpc` set to `"2.0"`, a string `method`,
an object `params`, and an optional `id`. An ID may be a string, finite
number, or null. A missing ID makes an otherwise valid request a
notification. Its success or method error produces no reply. An explicit
null ID receives a reply with a null ID. An invalid request envelope
receives an invalid-request response with a null ID. A batch may contain
1–8 calls. Batch replies preserve request order and omit notifications.
An empty or oversized batch returns one invalid-request response.

| Method | Parameter object | Result object |
| --- | --- | --- |
| `service.health` | `{}` | `{"status":"ok","version":"1.0"}` |
| `lambda.typecheck` | `{"source":"…"}` | `{"type":"<formatted type>"}` |
| `lambda.interpret` | `{"source":"…"}` | `{"type":"<formatted type>","value":"<formatted value>"}` |
| `lambda.compile` | `{"source":"…","target":"python"}` or target `"javascript"` | `{"target":"<target>","code":"<generated source>"}` |

Source must be a nonblank string of at most 16,384 UTF-8 bytes.
Interpretation runs in a worker with a two-second deadline per call,
including its parsing and type checking. Standalone type checking and
compilation use the same source-size bound and do not run the evaluator.
Compilation returns generated source as text.

A successful reply has `jsonrpc`, `id`, and `result`. A failed reply has
`jsonrpc`, `id`, and `error`, with an integer `code` and string `message`.
Syntax diagnostics can also include `data: {"line": 1, "column": 1}` when
the parser supplies a location.

| Code | Meaning |
| --- | --- |
| `-32700` | Invalid UTF-8 or malformed JSON |
| `-32600` | Invalid request envelope or invalid batch |
| `-32601` | Unknown method |
| `-32602` | Invalid parameters |
| `-32603` | Internal error |
| `-32010` | LAMBDA3 syntax error |
| `-32011` | LAMBDA3 type error |
| `-32012` | Interpretation timeout |

## Examples

Interpret a saved source snapshot.

```json
{"jsonrpc":"2.0","id":"case-1","method":"lambda.interpret","params":{"source":"6 * 7"}}
```

```json
{"jsonrpc":"2.0","id":"case-1","result":{"type":"sint","value":"42"}}
```

The following source reaches the type checker and returns a type error.

```json
{"jsonrpc":"2.0","id":"case-2","method":"lambda.interpret","params":{"source":"1 + true"}}
```

```json
{"jsonrpc":"2.0","id":"case-2","error":{"code":-32011,"message":"+: expected bool, got sint"}}
```
