# MCP Manifest Lock

**A tool name is not a stable security boundary.**

An agent may review a tool called `inventory`, then discover a tool with the same name but a different argument schema, description, or behavior hints. The previous review should not quietly carry forward. MCP supports changing tool lists and explicitly treats annotations as untrusted unless the server is trusted ([MCP tool specification](https://modelcontextprotocol.io/specification/2026-07-28/server/tools), [annotation guidance](https://blog.modelcontextprotocol.io/posts/2026-03-16-tool-annotations/)).

Manifest Lock is a dependency-free local preflight for detecting **observable definition drift**. It compares the complete reviewed manifest with the currently observed manifest. It never invokes tools or grants authority.

## Run it

Node.js 22+; no install, model, API key, network, or database.

```sh
node --test manifest.test.mjs
node cli.mjs pin example-server.json example-tools.json > lock.json
node cli.mjs check lock.json example-server.json example-tools.json
node cli.mjs check lock.json example-server.json example-changed.json
```

The first check returns `MATCH`, exit 0. The second returns `REVIEW_REQUIRED`, exit 2, and identifies `inventory`. The synthetic changed descriptor adds an adjustment argument with a default, while leaving the name and read-only hint unchanged. No inventory is accessed or modified. Malformed input returns exit 1.

## Host integration

1. Obtain a stable server identity and installation identifier from trusted host configuration, **not** from server-provided metadata. An installation might identify a pinned deployment and its authorization context. Do not place credentials in the identifier.
2. Collect every page of `tools/list` through the authenticated connection. Review the complete list and store the locally generated lock in protected host storage.
3. Recollect on connection/reconnection, list-change notification and before carrying forward a review. Compare before reuse. A change means discard the old review and return to the host's review process. Reject incomplete collections; do not automatically overwrite the lock.
4. Independently authorize each action at dispatch time. A matching manifest is only one prerequisite, never permission.

```js
import { pin, compare } from './manifest.mjs';

// Host-owned identifiers and fully collected descriptors.
const lock = pin(serverIdentity, reviewedTools);
const result = compare(lock, currentIdentity, observedTools);
if (result.status !== 'MATCH') {
  // Invalidate review; do not dispatch.
}
```

Object key order and tool-list order are normalized; arrays within the descriptor retain order. Every descriptor field is hashed, including unknown metadata. Duplicate tool names, malformed locks and excessive JSON complexity are rejected. Conservative changes such as description edits or array reordering may trigger review even when semantics are unchanged.

## Trust boundaries

This is not an MCP proxy, JSON Schema validator, signed manifest format, attack detector, or authorization service. A hostile server may change behavior without changing its advertised definitions, misrepresent what its tools do, equivocate between listing and execution, or change after a successful check. The host still needs authenticated transport, direct dispatch controls and version-bound execution where supported. The lock is locally trusted input; a hash is not a signature, and an actor capable of replacing the trusted lock can rehash it. Inputs must be parsed JSON with duplicate-key rejection and bounded collection handled at the host boundary; this implementation checks parsed values, not original JSON lexemes, and its CLI uses normal JSON.parse. The hash is a versioned local ECMAScript encoding, not a cross-language canonicalization standard.

## License

MIT, as in the parent repository. Synthetic examples only. No private data.
