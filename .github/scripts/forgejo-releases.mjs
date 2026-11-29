import { execFileSync } from 'node:child_process';

const { GITHUB_API_URL, GITHUB_REPOSITORY, GITHUB_SHA, GITHUB_REF, FORGEJO_TOKEN } = process.env;
const api = `${GITHUB_API_URL}/repos/${GITHUB_REPOSITORY}`;
const git = (...args) => execFileSync('git', ['-c', `safe.directory=${process.cwd()}`, ...args], { encoding: 'utf8' }).trim();
const versionTag = /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$/;

async function request(path, body) {
  return fetch(`${api}/${path}`, {
    method: body ? 'POST' : 'GET', redirect: 'error',
    headers: { Authorization: `token ${FORGEJO_TOKEN}`, 'Content-Type': 'application/json' },
    body: body && JSON.stringify(body),
  });
}

async function released(tag) {
  const response = await request(`releases/tags/${tag}`);
  if (response.status === 404) return false;
  if (!response.ok) throw Error(`Cannot read release ${tag}: HTTP ${response.status}`);
  const release = await response.json();
  if (release.tag_name !== tag || release.draft) throw Error(`Unexpected release or existing draft for ${tag}`);
  return true;
}

if (git('rev-parse', 'HEAD') !== GITHUB_SHA) throw Error('Checkout does not match the validated commit');
const main = GITHUB_REF === 'refs/heads/main';
if (!main && !GITHUB_REF.startsWith('refs/tags/')) throw Error('Expected main or a release tag');
const tags = main ? git('tag', '--merged', 'HEAD', '--sort=version:refname').split('\n').filter(t => versionTag.test(t))
                  : [GITHUB_REF.slice('refs/tags/'.length)];
for (const tag of tags) {
  if (!versionTag.test(tag)) throw Error(`Invalid version tag: ${tag}`);
  const ref = `refs/tags/${tag}`;
  const sha = git('rev-parse', `${ref}^{commit}`);
  if (!main && sha !== GITHUB_SHA) throw Error(`Tag ${tag} moved after validation`);
  if (await released(tag)) continue;
  if (git('show', `${sha}:VERSION`) !== tag) throw Error(`Tag ${tag} does not match its VERSION`);
  const current = await request(`tags/${tag}`);
  if (!current.ok) throw Error(`Cannot verify tag ${tag}: HTTP ${current.status}`);
  const remote = await current.json();
  if (![git('rev-parse', ref), sha].includes(remote.commit?.sha)) throw Error(`Remote tag ${tag} changed`);
  const response = await request('releases', { tag_name: tag, target_commitish: sha, name: tag, body: `Source commit: ${sha}` });
  if (response.status !== 201 && response.status !== 409) {
    const error = await response.json().catch(() => ({}));
    throw Error(`Cannot publish ${tag}: HTTP ${response.status} (${error.message ?? response.statusText})`);
  }
  if (!await released(tag)) throw Error(`Release ${tag} was not published`);
  console.log(`Published Forgejo release ${tag}`);
}
