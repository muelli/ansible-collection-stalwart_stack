# Stalwart behind Caddy, in five Ansible roles

| Role | Does |
| --- | --- |
| `stalwart_install` | Pinned, checksummed Stalwart server and `stalwart-cli`, user, systemd unit, `config.json`, fallback admin |
| `caddy_front` | Caddy with DNS plugins, TLS for every web name, sites for Stalwart and other domains, certificate sync |
| `caddy_user_instances` | Socket-activated Caddy per user, behind the front Caddy |
| `stalwart_config` | Listeners, DNS providers, certificates, domains, relays and accounts, applied with `stalwart-cli apply` |
| `bulwark` | Bulwark webmail as a Podman Quadlet container (optional) |

`playbook.yml` runs them in this order; the plan references the certificates Caddy obtains.

## Use

```
cp examples/hosts.example.ini inventory/hosts.ini           # inventory/ is git-ignored
cp examples/group_vars-all.example.yml inventory/group_vars/all.yml
ansible-vault encrypt_string ...                             # secrets go in a vault
ansible-playbook -i inventory/hosts.ini playbook.yml
```

Needs ansible-core >= 2.16; the target is Debian or Ubuntu with systemd, x86_64 or aarch64.

From Galaxy, the roles are the collection `muelli.stalwart_stack`:

```bash
ansible-galaxy collection install muelli.stalwart_stack
ansible-playbook -i inventory/hosts.ini muelli.stalwart_stack.site
```

All variables are documented in each role's `defaults/main.yml`.

## How the pieces fit

* Caddy owns ports 80 and 443 and all certificates (DNS-01, or its internal CA with
  `caddy_tls_mode: internal` for tests).
* Stalwart's web side listens on `127.0.0.1:8008` and expects PROXY protocol v2 from Caddy. It serves the
  mail ports itself, with certificates copied over from Caddy.
* The plan is applied through a loopback listener (`127.0.0.1:8081`), or a temporary recovery instance
  if that fails. It is re-applied when it changes, or with `-e stalwart_force_apply=true`.

## Things to know

* The CLI has to match the server version.
* Ports 80 and 443 must be free. List units to stop and disable in `stalwart_conflicting_services`,
  e.g. `[apache2, postfix, dovecot]`.
* On DebOps hosts, use the groups of `examples/hosts.example.ini`, so DebOps does not restart those units.
* The plan contains secrets; it is written `0600` and hidden from output. The fallback admin password
  (at least 12 characters) is required.
* Domains with a relay in `sender_domain_routing` must not set `dns:`, which would overwrite their SPF
  record, unless the relay has `manages_spf: true`.
* `caddy_user_instances` expects the accounts to exist.
* New versions need their sha256 in `stalwart_checksums` / `stalwart_cli_checksums`;
  `scripts/update-versions` does that.
* `stalwart_install_vandelay: true` installs Vandelay, to migrate mail, contacts and calendars.
* `stalwart-env <command>` (root) runs a command with the admin login, e.g.
  `stalwart-env stalwart-cli query Domain`.
* `caddy_build_method` is `download`, `xcaddy` (built on the controller, needs only podman) or `binary`.
  When pinning the Caddy version for `xcaddy`, pin the modules too.

## Firewall

The roles do not touch it. Open TCP 25, 465, 587, 143, 993, 4190, 80 and 443.
For DebOps see `examples/ferm.example.yml`.

## Host names and domains

`stalwart_hostname` is where Stalwart listens and what every domain's MX and SRV records point at.
Everything on that name goes to Stalwart, so nothing else can be served there.

Mail domains (`stalwart_domains`) send only a few subdomains to Stalwart (`mta-sts`, `autoconfig`, ...).
The bare domain is free for your own site, via `caddy_domains` or `caddy_user_instances`;
`serve_http: true` gives it to Stalwart instead.

```yaml
stalwart_hostname: mail.example.org
stalwart_domains:
  - { name: example.org, dns: spaceship }
  - { name: test.example.org, dns: spaceship, zone_origin: example.org }  # inside another zone
caddy_user_instances:
  - name: foo
    hosts: [example.org, www.example.org]   # forwarded to foo
    sites:
      - name: www                           # ~foo/.config/caddy/conf.d/www.conf
        directive: |
          respond "Hello" 200
```

Each mail domain gets a wildcard certificate (needs `dns:`); `wildcard: false` gives every name its own.
`/` on the Stalwart host redirects to `stalwart_redirect_root` (default `/account`).

## Per-user Caddy

A host listed in an instance's `hosts` is forwarded to that user's Caddy over
`/run/caddy-user-sockets/<user>.sock`. It starts on the first request and stops after
`caddy_user_idle_time`. A `caddy_domains` entry of the same name takes precedence.

The role manages only the files named in `sites`; the user can add others to `~/.config/caddy/conf.d/`.

## Bulwark webmail

```yaml
bulwark_enabled: true
bulwark_hostname: webmail.example.org
bulwark_admin_password: "{{ vault_bulwark_password }}"
```

The browser talks to Stalwart directly, so Bulwark points at `https://<stalwart_hostname>`.
Caddy allows that origin via CORS; add other browser apps to `stalwart_cors_origins` (exact origins,
subdomains are not implied).

## Accounts, aliases, forwards and lists

```yaml
stalwart_accounts:
  - name: foo
    domain: example.org              # a present entry of stalwart_domains
    aliases: [info@example.org, shop@other.example]
  - name: bar                        # a forward needs an account
    domain: example.org
    forward_to: someone@provider.com # forward_keep_copy: true keeps a copy
stalwart_lists:
  - name: team
    domain: example.org
    recipients: [a@example.org, b@provider.com]
stalwart_domains:
  - name: old.example.org
    catch_all: team@example.org
```

Coming from Postfix `virtual_alias_maps`:

| Postfix target | Use |
|---|---|
| one local mailbox | `aliases` of that account |
| one external address | `forward_to` of an account |
| several addresses | a `stalwart_lists` entry |
| a whole `@domain` | `catch_all` of the domain |

* New accounts have no password, and existing passwords are never touched:
  `stalwart-cli update Account <id> --json '{"credentials":{"0":{"@type":"Password","secret":"..."}}}'`
* `aliases` is owned by the role: `[]` removes all, omitting it keeps the server's.
* `forward_to` sends with your own address as envelope sender. A list keeps the original sender, which
  fails SPF at external providers for mail from other domains.
* The apply is not atomic: if an entry fails, earlier ones are already updated.

## Groups and sharing

A group (`stalwart_groups`) is an address with mailbox, calendar and address book but no login.
Members list it in their `groups:` and can send as it.

`stalwart_collections` shares a folder, calendar or address book (`kind: folder|calendar|addressbook`),
creating it if needed:

```yaml
stalwart_groups:
  - {name: support, domain: example.org}
stalwart_accounts:
  - {name: foo, domain: example.org, groups: [support@example.org]}
  - {name: bar, domain: example.org}
stalwart_collections:
  - owner: foo@example.org
    kind: folder
    name: Projects/Alpha
    share_with:
      bar@example.org: [mayReadItems, maySetSeen]
  - {owner: support@example.org, kind: calendar, name: Rota, share_with: {bar@example.org: [mayReadItems]}}
```

* `share_with` replaces the collection's whole sharing list; omitting it keeps it. Rights are JMAP names.
* `properties:` sets JMAP properties such as `color` or `sortOrder`; `rename_from:` renames in place.
* Sharing is not inherited by sub-folders and does not allow sending as the owner (use a group).
* Duplicate collection names make the entry fail.
* To delete a group, remove its members first. `state: absent` deletes a non-empty collection only with
  `remove_content: true`.

## Refusing or filtering addresses

* `{address: ..., enabled: false}` in `aliases` refuses the address at RCPT TO, unless a `catch_all`
  takes it.
* `stalwart_recipient_policies` acts on addresses that do deliver:

```yaml
stalwart_recipient_policies:
  - {address: shop@example.org, action: spam}         # to Junk
  - {address: old@example.org, action: discard}       # silently dropped
  - {address: 'block-*@example.org', action: reject}  # 550 after DATA
  - {address: gone@example.org, state: absent}
```

The verdict applies to the whole message, and any address in it counts, including `From:` and `Cc:`.

## Sender rules

* `sender_domain_routing` picks a relay from `stalwart_relay_hosts` by envelope sender:
  `user@example.org` or `'@example.org'`; addresses win over domains.
* Stalwart checks the envelope sender of authenticated users, not the `From:` header.
  `stalwart_enforce_from_header: true` refuses a mismatch (exceptions:
  `stalwart_enforce_from_header_except`).

## Checks and alerts

After applying, the role verifies DNS (every record Stalwart wants exists) and STARTTLS on each MX,
and republishes stale MX and CNAME records (`stalwart_dns_republish`).

| Variable | Effect |
| --- | --- |
| `stalwart_check_mail_only` | run only the check |
| `stalwart_check_mail_fatal` | fail the run on problems |
| `stalwart_check_mail_send` | also send a test mail to mail.tm (external) and verify DKIM, SPF, DMARC |
| `stalwart_check_mail_healthcheck_uuid` | ping healthchecks.io |
| `stalwart_check_mail: false` | skip the check |

`stalwart_webhooks` posts ACME, certificate and DNS failures to an endpoint of yours.

## Web applications

```yaml
stalwart_applications:
  - description: Some app
    url_prefix: [/app]                       # one path segment only
    resource_url: https://example.org/app.zip
```

## Setting up a phone

`scripts/thunderbird-qr user@example.org -s mail.example.org` draws a QR code for Thunderbird for
Android (mail only; needs `qrencode`). The code holds the password in clear text.

## Running one role

`--tags <role name>` runs one role. `--start-at-task` does not work.

## Removing things

* Set `state: absent` on domains, accounts, groups, lists, collections, relays, listeners and user
  instances. **Deleting an account deletes its mail.** DNS providers: `stalwart_absent_dns_providers`.
* `forward_to: ~` removes a forward.
* The default domain (first present entry) can only be removed after putting another one first.
  Remove a domain's accounts and lists in the same run.
* DNS records of a removed domain stay; delete them at the provider.
* Whole roles: `stalwart_install_state`, `caddy_front_state`, `bulwark_state: absent`. Data stays unless
  the matching `*_purge_data` is true.
* Everything: `ansible-playbook teardown.yml -e stalwart_purge_data=true ...`

## Development

`tests/run.sh` runs offline checks (syntax, rendered plans, `ansible-lint`). Real-server behaviour was
tested by hand on Ubuntu 26.04 VMs; push notifications and relaying through real servers are untested.

To release, bump `version` in `galaxy.yml`, add a `## <version>` section to `CHANGELOG.md`, commit, then
`git tag v<version> && git push origin v<version>` (needs the `GALAXY_API_KEY` secret).

## License

GPL-3.0-or-later. See `LICENSE`.
