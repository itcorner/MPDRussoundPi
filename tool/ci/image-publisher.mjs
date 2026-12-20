import {createHash} from "node:crypto";
import {writeFileSync, readFileSync, unlinkSync, renameSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {execFileSync} from "node:child_process";
import {pathToFileURL} from "node:url";
import {setTimeout as wait} from "node:timers/promises";
import {imagePolicy, imageEventPolicy, validateImageSource} from "./image-policy.mjs";
import {registryToken} from "./check-registry-access.mjs";
import {recoveryGate, loadPreparedArtifacts} from "./publication-plan.mjs";
import {verifyArchive} from "./verify-image-archive.mjs";

const indexType = "application/vnd.oci.image.index.v1+json";
const manifestType = "application/vnd.oci.image.manifest.v1+json";
const digestOf = bytes => `sha256:${createHash("sha256").update(bytes).digest("hex")}`;
const readbackDelays = [0, 1000, 2000, 4000, 8000];

export function assembleImage(readers, sha, version) {
  const blobs = new Map();
  const manifests = new Map();
  const descriptors = [];
  function visit(read, descriptor) {
    if (!/^sha256:[0-9a-f]{64}(?![\s\S])/.test(descriptor.digest)) throw new Error("Invalid OCI descriptor digest");
    const bytes = read(`blobs/sha256/${descriptor.digest.slice(7)}`);
    if (digestOf(bytes) !== descriptor.digest || bytes.length !== descriptor.size) {
      throw new Error("OCI descriptor checksum or size mismatch");
    }
    if ([indexType, manifestType].includes(descriptor.mediaType)) {
      const value = JSON.parse(bytes);
      for (const child of value.manifests ?? [value.config, ...value.layers]) visit(read, child);
      manifests.set(descriptor.digest, {bytes, mediaType: descriptor.mediaType});
    } else {
      blobs.set(descriptor.digest, bytes);
    }
  }
  for (const arch of ["amd64", "arm64"]) {
    const read = readers[arch];
    if (typeof read !== "function") throw new Error(`Missing ${arch} archive`);
    verifyArchive(read, arch, sha, version);
    let index = JSON.parse(read("index.json"));
    if (index.manifests.length === 1 && index.manifests[0].mediaType === indexType) {
      const root = index.manifests[0];
      visit(read, root);
      index = JSON.parse(manifests.get(root.digest).bytes);
    }
    if (index.manifests.length !== 2) throw new Error("Expected one runtime and one attestation per platform");
    for (const descriptor of index.manifests) {
      visit(read, descriptor);
      descriptors.push(descriptor);
    }
  }
  const bytes = Buffer.from(JSON.stringify({schemaVersion: 2, mediaType: indexType, manifests: descriptors}));
  return {bytes, digest: digestOf(bytes), blobs, manifests, sha, version};
}

class Registry {
  constructor(endpoint) {
    this.endpoint = new URL(endpoint);
  }

  async request(path, options = {}, allowMissing = false) {
    const url = new URL(path, this.endpoint);
    if (url.origin !== this.endpoint.origin) throw new Error("Registry request left the local endpoint");
    const response = await fetch(url, {...options, redirect: "error",
      signal: options.signal ?? AbortSignal.timeout(120_000)});
    if (allowMissing && response.status === 404) return null;
    if (!response.ok) throw new Error(`Local registry request failed: HTTP ${response.status}`);
    return response;
  }

  path(repository, resource) {
    if (!/^[a-z0-9_-]+\/mpdrussoundpi-(web|ser2net)(?![\s\S])/.test(repository)) {
      throw new Error("Unexpected image repository");
    }
    return `/v2/${repository}/${resource}`;
  }

  async tags(repository) {
    const first = this.path(repository, "tags/list?n=100");
    let next = first;
    const visited = new Set();
    const tags = new Set();
    while (next) {
      const url = new URL(next, this.endpoint);
      if (url.pathname !== new URL(first, this.endpoint).pathname || visited.has(url.href)) {
        throw new Error("Invalid registry pagination");
      }
      visited.add(url.href);
      const response = await this.request(url.href, {}, true);
      if (!response) {
        if (visited.size !== 1) throw new Error("Registry inventory disappeared during pagination");
        return [];
      }
      const body = await response.json();
      if (body.name !== repository || !(body.tags === null || Array.isArray(body.tags))) {
        throw new Error("Malformed registry inventory");
      }
      for (const tag of body.tags ?? []) {
        if (typeof tag !== "string" || tags.has(tag)) throw new Error("Invalid or duplicate registry tag");
        tags.add(tag);
      }
      const link = response.headers.get("link");
      if (link && !/^<[^>]+>;\s*rel="next"$/.test(link)) throw new Error("Invalid registry pagination link");
      next = link ? /^<([^>]+)>/.exec(link)[1] : null;
    }
    return [...tags];
  }

  async manifest(repository, reference, signal) {
    const response = await this.request(this.path(repository, `manifests/${encodeURIComponent(reference)}`),
      {headers: {Accept: `${indexType}, ${manifestType}`}, signal}, true);
    if (!response) return null;
    const bytes = Buffer.from(await response.arrayBuffer());
    const digest = digestOf(bytes);
    if (response.headers.get("docker-content-digest") !== digest) throw new Error("Registry manifest digest mismatch");
    return {bytes, digest};
  }

  async upload(repository, image) {
    for (const [digest, bytes] of image.blobs) {
      const exists = await this.request(this.path(repository, `blobs/${digest}`), {method: "HEAD"}, true);
      if (!exists) {
        const upload = await this.request(this.path(repository, "blobs/uploads/"), {method: "POST"});
        const location = upload.headers.get("location");
        if (!location) throw new Error("Missing registry upload location");
        const url = new URL(location, this.endpoint);
        url.searchParams.set("digest", digest);
        await this.request(url.href, {method: "PUT", headers: {"Content-Type": "application/octet-stream"}, body: bytes});
      }
    }
    for (const [digest, manifest] of image.manifests) {
      await this.put(repository, digest, manifest.bytes, manifest.mediaType);
    }
  }

  async put(repository, reference, bytes, mediaType = indexType, {mutableAlias = false} = {}) {
    await this.request(this.path(repository, `manifests/${encodeURIComponent(reference)}`),
      {method: "PUT", headers: {"Content-Type": mediaType}, body: bytes});
    const expected = digestOf(bytes);
    // Docker Hub can answer 404 for a moment right after a write (v0.9.0 stopped half published
    // that way), so every write waits for its read-back within 25 s without repeating the PUT.
    // Only a mutable alias may also read a stale manifest; an exact tag or digest that reads a
    // different manifest fails at once.
    const signal = AbortSignal.timeout(25_000);
    for (const delay of readbackDelays) {
      if (delay) await wait(delay, undefined, {signal});
      const actual = await this.manifest(repository, reference, signal);
      if (actual?.digest === expected) return;
      console.warn(`Registry read-back ${repository}:${reference}: expected ${expected}, observed ${actual?.digest ?? "404"}`);
      if (actual && !mutableAlias) break;
    }
    throw new Error(`Written registry manifest failed digest verification: ${repository}:${reference}`);
  }

  async verify(repository, image, reference) {
    if ((await this.manifest(repository, reference))?.digest !== image.digest) throw new Error("Exact manifest mismatch");
    for (const [digest] of image.manifests) {
      if ((await this.manifest(repository, digest))?.digest !== digest) throw new Error("Missing child manifest");
    }
    for (const [digest] of image.blobs) {
      const response = await this.request(this.path(repository, `blobs/${digest}`));
      if (digestOf(Buffer.from(await response.arrayBuffer())) !== digest) throw new Error("Registry blob checksum mismatch");
    }
  }
}

export class LocalRegistry extends Registry {
  constructor(endpoint) {
    super(endpoint);
    if (this.endpoint.protocol !== "http:" || !["127.0.0.1", "localhost"].includes(this.endpoint.hostname) ||
        this.endpoint.username || this.endpoint.password || this.endpoint.pathname !== "/") {
      throw new Error("Registry writes are restricted to a disposable local registry");
    }
  }
}

export class DockerHubRegistry extends Registry {
  constructor(namespace, username, password, fetchRequest = fetch) {
    super("https://registry-1.docker.io");
    if (!/^[a-z0-9_-]+(?![\s\S])/.test(namespace) || !username || !password) {
      throw new Error("Docker Hub namespace, username and token are required");
    }
    this.namespace = namespace;
    this.username = username;
    this.password = password;
    this.fetchRequest = fetchRequest;
    this.tokens = new Map();
  }

  async request(path, options = {}, allowMissing = false) {
    const url = new URL(path, this.endpoint);
    const match = /^\/v2\/([a-z0-9_-]+\/mpdrussoundpi-(?:web|ser2net))\//.exec(url.pathname);
    if (url.origin !== this.endpoint.origin || url.username || url.password || url.hash ||
        !match || !match[1].startsWith(`${this.namespace}/`)) {
      throw new Error("Docker Hub request left the intended repositories");
    }
    const repository = match[1];
    let grant = this.tokens.get(repository);
    if (!grant || Date.now() - grant.created > 60_000) {
      const fetchToken = (url, init) => this.fetchRequest(url, {...init,
        signal: options.signal ? AbortSignal.any([options.signal, init.signal]) : init.signal});
      grant = {token: await registryToken(repository, this.username, this.password, fetchToken), created: Date.now()};
      this.tokens.set(repository, grant);
    }
    let response = await this.fetchRequest(url.href, {...options, redirect: "manual",
      signal: options.signal ?? AbortSignal.timeout(120_000),
      headers: {...options.headers, Authorization: `Bearer ${grant.token}`}});
    if ([302, 307].includes(response.status) && ["GET", "HEAD"].includes(options.method ?? "GET")) {
      const location = new URL(response.headers.get("location"), url);
      if (location.protocol !== "https:" || location.username || location.password) {
        throw new Error("Unsafe registry download redirect");
      }
      response = await this.fetchRequest(location.href, {method: options.method ?? "GET",
        redirect: "error", signal: options.signal ?? AbortSignal.timeout(120_000)});
    }
    if (allowMissing && response.status === 404) {
      if (options.method === "HEAD") return null;
      const body = await response.json();
      if (!Array.isArray(body.errors) || body.errors.length === 0 || !body.errors.every(error =>
        ["MANIFEST_UNKNOWN", "BLOB_UNKNOWN", "NAME_UNKNOWN"].includes(error.code))) {
        throw new Error("Unexpected Docker Hub missing-resource response");
      }
      return null;
    }
    if (!response.ok) throw new Error(`Docker Hub registry request failed: HTTP ${response.status}`);
    return response;
  }
}

async function publishLocked({registry, namespace, channel, version, sha, images, journalPath,
  checkSource, recoveryApproved = false}) {
  const exact = imagePolicy(channel, version, sha).exact;
  if (typeof recoveryApproved !== "boolean") throw new Error("Recovery approval must be an explicit boolean");
  if (!journalPath || typeof checkSource !== "function") throw new Error("Journal and source checks are required");
  for (const image of ["web", "ser2net"]) {
    if (!images[image] || images[image].sha !== sha || images[image].version !== exact ||
        digestOf(images[image].bytes) !== images[image].digest) throw new Error("Missing or invalid assembled image");
  }
  const expected = {namespace, channel, version, sha, exact,
    digests: Object.fromEntries(["web", "ser2net"].map(image => [image, images[image].digest]))};
  if (recoveryApproved) {
    const journal = JSON.parse(readFileSync(journalPath, "utf8"));
    if (JSON.stringify(journal.expected) !== JSON.stringify(expected)) throw new Error("Recovery journal does not match artifacts");
  } else {
    writeFileSync(journalPath, JSON.stringify({expected, phase: "prepared"}, null, 2), {flag: "wx", flush: true});
  }
  const save = phase => {
    writeFileSync(`${journalPath}.next`, JSON.stringify({expected, phase}, null, 2), {flag: "wx", flush: true});
    renameSync(`${journalPath}.next`, journalPath);
  };
  await checkSource(false);
  // Preflight both repositories before the first upload.
  for (const image of ["web", "ser2net"]) {
    const repository = `${namespace}/mpdrussoundpi-${image}`;
    const actual = await registry.manifest(repository, exact);
    const tags = await registry.tags(repository);
    if (actual && recoveryApproved) recoveryGate(images[image].digest, actual.digest, true);
    else imagePolicy(channel, version, sha, actual ? [...tags, exact] : tags);
  }
  for (const image of ["web", "ser2net"]) {
    const repository = `${namespace}/mpdrussoundpi-${image}`;
    const assembled = images[image];
    const actual = await registry.manifest(repository, exact);
    if (actual) recoveryGate(assembled.digest, actual.digest, recoveryApproved);
    else {
      await registry.upload(repository, assembled);
      if (await registry.manifest(repository, exact)) throw new Error("Exact tag appeared during upload; recovery required");
      await checkSource(false);
      await registry.put(repository, exact, assembled.bytes);
    }
    await registry.verify(repository, assembled, exact);
    save(`verified-${image}`);
  }
  for (const image of ["web", "ser2net"]) {
    const repository = `${namespace}/mpdrussoundpi-${image}`;
    await registry.verify(repository, images[image], exact);
    const tags = await registry.tags(repository);
    const aliases = imagePolicy(channel, version, sha, tags.filter(tag => tag !== exact)).aliases;
    for (const alias of aliases) {
      const freshTags = await registry.tags(repository);
      if (!imagePolicy(channel, version, sha, freshTags.filter(tag => tag !== exact)).aliases.includes(alias)) {
        throw new Error("Alias eligibility changed during promotion");
      }
      const alreadyMatches = recoveryApproved &&
        (await registry.manifest(repository, alias))?.digest === images[image].digest;
      await checkSource(channel === "development");
      if (!alreadyMatches) {
        await registry.put(repository, alias, images[image].bytes, indexType, {mutableAlias: true});
      }
      save(`promoted-${image}-${alias}`);
    }
  }
  save("complete");
  return expected;
}

export async function publishImages(options) {
  const {registry, namespace} = options;
  if (!(registry instanceof Registry) || !/^[a-z0-9_-]+(?![\s\S])/.test(namespace)) {
    throw new Error("Publication requires a registry transport and a valid namespace");
  }
  const key = createHash("sha256").update(`${registry.endpoint.href}/${namespace}`).digest("hex");
  const lock = join(tmpdir(), `mpdrussoundpi-publication-${key}.lock`);
  // A crashed process leaves evidence: never silently steal its publication lock.
  writeFileSync(lock, JSON.stringify({pid: process.pid, journal: options.journalPath}), {flag: "wx"});
  try {
    return await publishLocked(options);
  } finally {
    unlinkSync(lock);
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const {MODE, LOCAL_REGISTRY_URL, DOCKERHUB_NAMESPACE, CHANNEL, VERSION = "", GITHUB_SHA,
    ARTIFACT_ROOT, PUBLICATION_JOURNAL, RECOVERY_APPROVED, DOCKERHUB_USERNAME, DOCKERHUB_TOKEN,
    DEVELOPMENT_PUBLICATION_ENABLED, RELEASE_PUBLICATION_ENABLED, GITHUB_EVENT_NAME, GITHUB_REF,
    PUBLICATION_SOURCE_SHA} = process.env;
  const sha = MODE === "recover-development" ? PUBLICATION_SOURCE_SHA : GITHUB_SHA;
  let registry;
  if (MODE === "local-test") registry = new LocalRegistry(LOCAL_REGISTRY_URL);
  else if (MODE === "publish-development" && DEVELOPMENT_PUBLICATION_ENABLED === "true" &&
      CHANNEL === "development" && VERSION === "" && RECOVERY_APPROVED !== "true") {
    const event = imageEventPolicy({mode: "publish", eventName: GITHUB_EVENT_NAME, ref: GITHUB_REF});
    if (event.channel !== "development") throw new Error("Only develop branch pushes can publish");
    registry = new DockerHubRegistry(DOCKERHUB_NAMESPACE, DOCKERHUB_USERNAME, DOCKERHUB_TOKEN);
  } else if (MODE === "publish-release" && RELEASE_PUBLICATION_ENABLED === "true" &&
      RECOVERY_APPROVED !== "true") {
    // Release candidates and stable releases: only from a pushed version tag, whose channel
    // and version must be exactly what the workflow passes (docs/plans/general_done_release-channels.md).
    const event = imageEventPolicy({mode: "publish", eventName: GITHUB_EVENT_NAME, ref: GITHUB_REF});
    if (!["candidate", "stable"].includes(event.channel) || event.channel !== CHANNEL || event.version !== VERSION) {
      throw new Error("Release publication requires a version tag push matching the channel and version");
    }
    registry = new DockerHubRegistry(DOCKERHUB_NAMESPACE, DOCKERHUB_USERNAME, DOCKERHUB_TOKEN);
  } else if (MODE === "recover-development" && DEVELOPMENT_PUBLICATION_ENABLED === "true" &&
      GITHUB_EVENT_NAME === "workflow_dispatch" && GITHUB_REF === "refs/heads/main" &&
      CHANNEL === "development" && VERSION === "" && RECOVERY_APPROVED === "true") {
    registry = new DockerHubRegistry(DOCKERHUB_NAMESPACE, DOCKERHUB_USERNAME, DOCKERHUB_TOKEN);
  } else throw new Error("Docker Hub publication is disabled for this mode, event or channel");
  const exact = imagePolicy(CHANNEL, VERSION, sha).exact;
  const {readers} = await loadPreparedArtifacts(ARTIFACT_ROOT, sha, exact);
  const images = Object.fromEntries(["web", "ser2net"].map(image =>
    [image, assembleImage(readers[image], sha, exact)]));
  const branch = CHANNEL === "stable" ? "main" : "develop";
  const checkSource = async requireTip => {
    execFileSync("git", ["fetch", "--no-tags", "origin",
      `+refs/heads/${branch}:refs/remotes/origin/${branch}`], {stdio: "pipe"});
    validateImageSource(CHANNEL, sha, {requireTip});
  };
  console.log(JSON.stringify(await publishImages({registry, namespace: DOCKERHUB_NAMESPACE,
    channel: CHANNEL, version: VERSION, sha, images, journalPath: PUBLICATION_JOURNAL,
    checkSource, recoveryApproved: RECOVERY_APPROVED === "true"}), null, 2));
}
