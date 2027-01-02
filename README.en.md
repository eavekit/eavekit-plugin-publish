<img src="docs/banner.svg" width="100%" alt="Publish: a dropped connection is no problem, it just keeps delivering">

# Publish

[简体中文](README.md) | English

[![Version](https://img.shields.io/github/v/release/eavekit/eavekit-plugin-publish?label=Version)](https://github.com/eavekit/eavekit-plugin-publish/releases/latest)
[![Tests](https://img.shields.io/github/actions/workflow/status/eavekit/eavekit-plugin-publish/check.yml?event=pull_request&label=Tests)](https://github.com/eavekit/eavekit-plugin-publish/actions/workflows/check.yml)
[![Framework](https://img.shields.io/badge/dynamic/regex?url=https%3A%2F%2Fraw.githubusercontent.com%2Feavekit%2Feavekit-plugin-publish%2Fmain%2Fpyproject.toml&search=eavekit%3E%3D%28%5B0-9.%5D%2B%29&replace=%E2%89%A5%20$1&label=Framework&color=blue)](https://github.com/eavekit/eavekit/releases)
[![Python](https://img.shields.io/python/required-version-toml?tomlFilePath=https%3A%2F%2Fraw.githubusercontent.com%2Feavekit%2Feavekit-plugin-publish%2Fmain%2Fpyproject.toml&label=Python)](https://www.python.org/downloads/)
[![License](https://img.shields.io/github/license/eavekit/eavekit-plugin-publish?label=License)](LICENSE)

Commits what you publish to GitHub, and retries automatically when it fails.

## What it does

- Publishing adds to a queue right away. If the network is down, it retries after 1, 5 and 30 minutes.
- Publishing can be scheduled. Until then you can view it, change the time or cancel. It's at most a minute late.
- Each publish is one commit, with the post and its images together. It never force-pushes.
- If the same file was also changed in the repository, publishing stops. Look at the changes, then overwrite or move it back to drafts.
- You can keep writing when GitHub can't be reached. An encrypted copy of the repository's posts is kept in the database.
- Keeps the last 200 publishing records. Click one to open its commit.
- Available in Simplified Chinese and English.

It doesn't generate or deploy the site, use pull requests, or support platforms other than GitHub.

## Install and turn on

Requires protocol 0.1 and framework 0.1.32. Supports SQLite, PostgreSQL, MySQL and MariaDB. Creating the plugin takes no arguments.

```bash
pip install vendor/*.whl
```

```python
kit = Kit(Site(), [Writing(), Publish()])
```

1. Create an App on GitHub. Give it only read and write access to contents (Contents), and install it only on your site's repository.
2. Fill in `publish_repo`, `publish_branch`, `publish_app` and `publish_key`. Nothing is published if any is missing. It takes effect as soon as all are filled in.
3. Test the connection in the admin panel. If it fails, you see why.

On a site with Plugin Manager, install it from the admin panel and it's ready to use. To add the page yourself:

```js
import publish from 'eavekit-publish-web/page.js'
```

Put `publish(host)` in the `plugins` of `createKit`.

If `publish_repo` is empty, publishing is off and Writing uses a folder on the server instead. Before you switch to another repository, wait until the queue has been published. Otherwise what's in the queue goes to the new repository.

To stop using it, wait until the queue has been published, then remove the plugin from the list and restart.

## Dependencies

- Install together with: [Safeguards](https://github.com/eavekit/eavekit-plugin-safety) 0.1.x. If your site provides `vault` itself, say so in `site.toml`. Otherwise startup fails with an error that shows how to write it:

```toml
[replace]
"eavekit/eavekit-plugin-safety" = "site"
```

- Required: the `vault` capability, from the site or another plugin. `seal(purpose, text)` encrypts, and `open(purpose, sealed)` decrypts and raises `ValueError` if it can't. The purpose is `publish.file`.
- For other plugins: the `content` capability, used by the Writing plugin.

| Name | What it's for |
|---|---|
| `on` | Whether a repository is filled in |
| `queued` | Always true. What's written has to wait in the queue |
| `timed` | Always true. `write` supports `at` |
| `all(db, folder)` | Returns `{path: content}`, including changes not yet published |
| `read(db, path)` | Reads one file. Returns `None` if it doesn't exist |
| `listing(db, folder)` | Returns `{path: {size, version, waiting}}`, including files in subfolders, without reading their content. `waiting` means not yet published |
| `write(db, files, versions_before, message, which="", at=None)` | Adds one commit to the queue. `at` is the scheduled time in milliseconds. A file whose content is `None` is deleted. A version is the value from `listing`, or the first 16 digits of the content's sha256, or an empty string for a new file. If a version doesn't match, it raises 409 and writes no files at all |

- For other plugins: the `github` capability, for plugins that need to read this repository, without entering the App again. If something isn't filled in or can't be reached, it raises `Trouble`. Its text can be shown to users as it is, and `status` is GitHub's status code, or 0 if there's none.

| Name | What it's for |
|---|---|
| `repo`, `branch`, `api` | The repository, branch and API address filled in now |
| `token()` | Returns a token that's valid for at least 5 minutes and can **only read** this repository's contents. Don't write it to logs |
| `call(method, path, body=None)` | The path starts after the repository, for example `/releases?per_page=10`. Returns parsed JSON. Read-only. To write, use `content` |

- Events it sends: when publishing is canceled, `publish.returned(db, which, {path: (content, version_before)})`, where the content of files to be deleted is `None`. After committing, `publish.queued`, which wakes the publishing thread right away. The task that runs every minute is there as a backup.
- For other plugins: if publishing keeps failing, `monitor.checks` reports it, which the Alerts plugin reads.
- Outside connections: connects to `publish_api`, which is GitHub's API.

## Settings

| Key | Name | Default | Description |
|---|---|---|---|
| `publish_repo` | Site repository | Empty | Written as `name/repository`. Nothing is published if it's empty |
| `publish_branch` | Branch to commit to | Empty | Required |
| `publish_app` | GitHub App ID | Empty | |
| `publish_key` | GitHub App private key | Empty | Stored encrypted |
| `publish_author` | Commit author | Empty | Written as `name <email>`. Uses the GitHub App if it's empty |
| `publish_paths` | Files to read | `content/posts/*.md, content/pages/*.md, data/*.yml, public/assets/image/posts/form/*` | Separate entries with commas. An asterisk doesn't match subfolders. Must include the files that Writing uses. The last one is for images in forms, such as payment codes, so that the old one can be compared before it's replaced |
| `publish_api` | GitHub API address | `https://api.github.com` | You usually don't need to change this |

## Permissions

| Key | What it allows | Suggested for |
|---|---|---|
| `publish:manage` | Manage the publishing queue | The owner |

## API

| Route | Who can call it | What it does |
|---|---|---|
| `GET /admin/publishing` | `publish:manage` | Lists commits not yet published, scheduled times and commits that are waiting |
| `GET /admin/publishing/sent` | `publish:manage` | Lists the last 50 publishing records with links to their commits |
| `POST /admin/publishing/check` | `publish:manage` | Tests the connection to the repository. Returns the latest commit and the number of files it can read, or 502 with the reason |
| `GET /admin/publishing/{jid}` | `publish:manage` | Shows the changes compared with what's in the repository now |
| `POST /admin/publishing/{jid}/again` | `publish:manage` | Retries now |
| `POST /admin/publishing/{jid}/when` | `publish:manage` | Changes the publishing time. Publishes now if `at` is `null` |
| `POST /admin/publishing/{jid}/force` | `publish:manage` | Overwrites what's in the repository, after looking at the changes |
| `POST /admin/publishing/{jid}/drop` | `publish:manage` | Cancels publishing and moves the post back to drafts |

## Tables

Some table names date from before this was a separate plugin and are still used.

| Table | What it stores | Personal data |
|---|---|---|
| `writing_copy` | Earlier name. A copy of the repository's posts and site data | Only posts the owner wrote, encrypted |
| `writing_jobs` | Earlier name. Commits waiting to be published | No, only post titles |
| `writing_job_files` | Earlier name. The files in each commit | Only posts the owner wrote, encrypted |
| `publish_files` | The list of files in the repository, only names and sizes | No |
| `publish_sent` | Publishing records, 200 kept | No, only post titles |

## Disable and remove

After you disable the plugin, what's not yet published stays in the tables and is published when you install it again. If you no longer need it, wait until the queue has been published, then drop these five tables. The posts in the repository aren't affected.

## Upgrade notes

For what changed in each version, how to upgrade and whether you can roll back, see [CHANGELOG.md](CHANGELOG.md) (Chinese).

## Development

```bash
pip install vendor/*.whl
pip install --find-links vendor -e '.[dev]'
pytest && (cd web && node --test)
```

[Testing](https://github.com/eavekit/eavekit/blob/main/docs/en/test-a-plugin.md) · [Releasing](https://github.com/eavekit/eavekit/blob/main/docs/release.md) (Chinese)

## License

[Apache-2.0](LICENSE)
