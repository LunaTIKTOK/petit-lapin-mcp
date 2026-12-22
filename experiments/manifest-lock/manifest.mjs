import { createHash } from 'node:crypto';

const MAX_DEPTH = 64;
const MAX_NODES = 100_000;
const TOOL_NAME = /^[A-Za-z0-9_.-]{1,128}$/;
const DIGEST = /^[a-f0-9]{64}$/;
const isRecord = value => value !== null && typeof value === 'object'
  && (Object.getPrototypeOf(value) === Object.prototype || Object.getPrototypeOf(value) === null);

/** Canonicalize parsed JSON, preserving array order and every object field. */
export function canonical(value) {
  let nodes = 0;
  function encode(item, depth) {
    if (++nodes > MAX_NODES || depth > MAX_DEPTH) throw new TypeError('JSON complexity limit exceeded');
    if (item === null || typeof item === 'boolean' || typeof item === 'string') return JSON.stringify(item);
    if (typeof item === 'number' && Number.isFinite(item)
        && (!Number.isInteger(item) || Number.isSafeInteger(item))) return JSON.stringify(item);
    if (Array.isArray(item)) {
      if (Object.keys(item).length !== item.length) throw new TypeError('Expected dense JSON array');
      return '[' + Array.from(item, child => encode(child, depth + 1)).join(',') + ']';
    }
    if (isRecord(item)) {
      return '{' + Object.keys(item).sort().map(key =>
        JSON.stringify(key) + ':' + encode(item[key], depth + 1)).join(',') + '}';
    }
    throw new TypeError('Expected parsed JSON');
  }
  return encode(value, 0);
}

const hash = value => createHash('sha256').update(canonical(value), 'utf8').digest('hex');
const text = value => typeof value === 'string' && value.length > 0 && value.length <= 512;
function identity(value) {
  if (!isRecord(value) || !text(value.id) || !text(value.installation)
      || Object.keys(value).length !== 2) throw new TypeError('Expected trusted server id and installation');
  return { id: value.id, installation: value.installation };
}

function seal(server, tools) {
  const manifest = { version: 1, server, tools };
  return { ...manifest, sha256: hash(manifest) };
}

/** All paginated tools/list results must have been collected by the trusted host. */
export function pin(server, descriptors) {
  const source = identity(server);
  if (!Array.isArray(descriptors) || descriptors.length > 10_000) throw new TypeError('Invalid tool list');
  const seen = new Set();
  const tools = descriptors.map(tool => {
    if (!isRecord(tool) || typeof tool.name !== 'string' || !TOOL_NAME.test(tool.name)
        || !isRecord(tool.inputSchema) || tool.inputSchema.type !== 'object')
      throw new TypeError('Invalid tool descriptor');
    if (seen.has(tool.name)) throw new TypeError('Duplicate tool name');
    seen.add(tool.name);
    return { name: tool.name, sha256: hash(tool) };
  });
  tools.sort((a, b) => a.name < b.name ? -1 : a.name > b.name ? 1 : 0);
  return seal(source, tools);
}

function verifyLock(lock) {
  if (!isRecord(lock) || lock.version !== 1 || !Array.isArray(lock.tools)
      || !DIGEST.test(lock.sha256 ?? '') || Object.keys(lock).length !== 4
      || lock.tools.length > 10_000) throw new TypeError('Malformed trusted lock');
  const server = identity(lock.server);
  let previous = '';
  for (const entry of lock.tools) {
    if (!isRecord(entry) || Object.keys(entry).length !== 2 || typeof entry.name !== 'string'
        || !TOOL_NAME.test(entry.name) || entry.name <= previous
        || typeof entry.sha256 !== 'string' || !DIGEST.test(entry.sha256))
      throw new TypeError('Malformed trusted lock entry');
    previous = entry.name;
  }
  if (seal(server, lock.tools).sha256 !== lock.sha256) throw new TypeError('Corrupt trusted lock');
}

/** A match is necessary for retaining a review, never authority to execute. */
export function compare(lock, server, descriptors) {
  verifyLock(lock);
  const observed = pin(server, descriptors);
  const expected = new Map(lock.tools.map(tool => [tool.name, tool.sha256]));
  const current = new Map(observed.tools.map(tool => [tool.name, tool.sha256]));
  const added = [...current.keys()].filter(name => !expected.has(name));
  const removed = [...expected.keys()].filter(name => !current.has(name));
  const changed = [...current.keys()].filter(name => expected.has(name) && expected.get(name) !== current.get(name));
  const identityChanged = lock.server.id !== observed.server.id
    || lock.server.installation !== observed.server.installation;
  return { status: lock.sha256 === observed.sha256 ? 'MATCH' : 'REVIEW_REQUIRED',
    identityChanged, added, removed, changed, expected: lock.sha256, observed: observed.sha256,
    authorized: false };
}
