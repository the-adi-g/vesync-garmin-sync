# Security

**Found a vulnerability?** Report it privately with
[Report a vulnerability](https://github.com/the-adi-g/vesync-garmin-sync/security/advisories/new),
not in a public issue.

**Opening an issue?** Leave out passwords, `.env`, and everything in the
`vesync-garmin` data folder. The tokens there give access to your accounts.

## How your logins are handled

- They are sent only to VeSync and Garmin. There is no server in between and no analytics.
- The VeSync password is kept in the system keychain, or in `.env` if you choose that.
  `.env` is ignored by git, and refused if other users of the computer can read it.
- The Garmin password is used once and not saved.
- Login tokens are stored outside this folder, readable only by you.
- Dependencies are pinned with hashes in `uv.lock`.

To revoke access, change your VeSync and Garmin passwords and delete the data folder.
