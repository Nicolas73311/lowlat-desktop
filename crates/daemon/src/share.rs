//! The invitation link, and the secret that makes it work.
//!
//! **A host that advertises a secret is invite-only.** The service lists the
//! secret with the host, and a peer that presents it may connect by the link
//! alone; the secret is what turns a public listing into one somebody has to be
//! told about. It is kept on disk so a restart does not silently open the host
//! up again, and it is only ever advertised while it is enabled and well formed
//! -- a host whose file was truncated must not advertise a secret no peer can
//! use.
//!
//! The peer half of the link is the account this host belongs to, read from the
//! environment the login writes (`KESSEL_HOST_PEER`), and is a base64url token:
//! the link is built from it verbatim, so anything else is refused here rather
//! than put on a listing.

use std::io::{Read as _, Write as _};
use std::os::unix::fs::{OpenOptionsExt as _, PermissionsExt as _};
use std::path::{Path, PathBuf};

/// Where the share lives.
///
/// **Root-owned and root-readable.** The unit makes this directory (see
/// `packaging/lowlatd.service`), because `ProtectSystem=full` leaves /etc
/// unwritable and the service runs as root. The name is the unit's
/// `StateDirectory`, so the two are one path rather than two that can drift.
pub(crate) const FILE: &str = "/var/lib/lowlat/share.json";

/// How many hex characters an invitation secret carries.
const SECRET_LEN: usize = 8;

/// The invitation state: whether it is offered, for which peer, and the secret.
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct Share {
    pub(crate) enabled: bool,
    pub(crate) peer: String,
    pub(crate) secret: String,
}

impl Default for Share {
    fn default() -> Self {
        Self {
            enabled: false,
            peer: String::new(),
            secret: String::new(),
        }
    }
}

impl Share {
    /// A fresh secret: `SECRET_LEN` hex characters from `SECRET_LEN / 2` bytes
    /// of platform entropy.
    ///
    /// **`/dev/urandom` by name rather than a random crate**, because this is
    /// four bytes on a control path taken at most once per rotation; the file
    /// has been the interface for as long as Unix has had one. The time-and-pid
    /// fallback exists so the function still answers on a machine where even
    /// that node is absent, and it is deliberately weaker and only ever a
    /// fallback.
    pub(crate) fn generate() -> String {
        let mut bytes = [0u8; SECRET_LEN / 2];
        if std::fs::File::open("/dev/urandom")
            .and_then(|mut file| file.read_exact(&mut bytes))
            .is_err()
        {
            let seed = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map_or(0, |elapsed| elapsed.as_nanos());
            let pid = u128::from(std::process::id());
            let mixed = seed ^ (pid << 64) ^ pid.rotate_left(17);
            let len = bytes.len();
            bytes.copy_from_slice(&mixed.to_le_bytes()[..len]);
        }
        hex(&bytes)
    }

    /// Whether a secret is the shape a link can carry: exactly `SECRET_LEN`
    /// lowercase hex characters. Uppercase is refused so one secret has one
    /// spelling.
    pub(crate) fn valid(secret: &str) -> bool {
        secret.len() == SECRET_LEN
            && secret
                .bytes()
                .all(|byte| matches!(byte, b'0'..=b'9' | b'a'..=b'f'))
    }

    /// The link a peer follows for this host and secret.
    ///
    /// Built rather than stored, so the peer it was made with is the peer it
    /// names; a stored link would be one more copy of the two fields to drift.
    pub(crate) fn link(peer: &str, secret: &str) -> String {
        format!("https://parsec.gg/g/{peer}/{secret}/")
    }

    /// The secret to put on the listing, or empty when nothing is offered.
    ///
    /// **Empty rather than stale.** A secret that is enabled but malformed is
    /// not advertised, so a peer is never sent to a link that cannot work.
    pub(crate) fn advertised(&self) -> &str {
        if self.enabled && Self::valid(&self.secret) {
            &self.secret
        } else {
            ""
        }
    }

    /// Read the share from disk. Absent, unreadable, or malformed is disabled,
    /// which is the safe direction: a file that cannot be trusted must not keep
    /// a host open.
    pub(crate) fn load() -> Self {
        Self::load_from(Path::new(FILE))
    }

    /// Write the share to disk atomically: a sibling `.new`, mode 0600, then a
    /// rename, so a reader either sees the old file or the new one and never a
    /// half-written one.
    pub(crate) fn persist(&self) -> std::io::Result<()> {
        self.persist_to(Path::new(FILE))
    }

    /// Turn the share on. **Refuses without a peer**: a link with no account to
    /// put in it names nobody, and generating a secret for it would make an
    /// invitation that no peer can be behind.
    pub(crate) fn enable(&mut self) -> Result<(), String> {
        let peer = peer_from_env();
        if !valid_peer(&peer) {
            return Err("no valid peer to share for".to_string());
        }
        self.peer = peer;
        if !Self::valid(&self.secret) {
            self.secret = Self::generate();
        }
        self.enabled = true;
        Ok(())
    }

    /// Turn the share off. The secret and peer are kept, so turning it back on
    /// reuses the invitation rather than invalidating links already handed out.
    pub(crate) fn disable(&mut self) {
        self.enabled = false;
    }

    /// Replace the secret, invalidating every link handed out so far.
    pub(crate) fn rotate(&mut self) {
        self.secret = Self::generate();
    }

    /// The share as the state a tray reads.
    pub(crate) fn json(&self) -> serde_json::Value {
        let link = self.advertised();
        serde_json::json!({
            "enabled": self.enabled,
            "peer": self.peer,
            "secret": self.secret,
            "link": if link.is_empty() {
                String::new()
            } else {
                Self::link(&self.peer, link)
            },
        })
    }

    fn load_from(path: &Path) -> Self {
        let Ok(bytes) = std::fs::read(path) else {
            return Self::default();
        };
        let Ok(value) = serde_json::from_slice::<serde_json::Value>(&bytes) else {
            return Self::default();
        };
        let share = Self {
            enabled: value
                .get("enabled")
                .and_then(serde_json::Value::as_bool)
                .unwrap_or(false),
            peer: value
                .get("peer")
                .and_then(serde_json::Value::as_str)
                .unwrap_or("")
                .to_string(),
            secret: value
                .get("secret")
                .and_then(serde_json::Value::as_str)
                .unwrap_or("")
                .to_string(),
        };
        // An enabled file that could not be advertised is disabled, so a
        // corrupt secret never reaches the listing.
        if share.enabled && share.advertised().is_empty() {
            return Self::default();
        }
        share
    }

    fn persist_to(&self, path: &Path) -> std::io::Result<()> {
        if let Some(dir) = path.parent() {
            std::fs::create_dir_all(dir)?;
        }
        let mut staging = path.as_os_str().to_owned();
        staging.push(".new");
        let staging = PathBuf::from(staging);
        let body = serde_json::json!({
            "enabled": self.enabled,
            "peer": self.peer,
            "secret": self.secret,
        })
        .to_string();
        {
            let mut file = std::fs::OpenOptions::new()
                .write(true)
                .create(true)
                .truncate(true)
                .mode(0o600)
                .open(&staging)?;
            file.write_all(body.as_bytes())?;
            file.sync_all()?;
        }
        // Set explicitly as well as at creation: a leftover `.new` from an
        // interrupted run was made with whatever mode then applied.
        std::fs::set_permissions(&staging, std::fs::Permissions::from_mode(0o600))?;
        std::fs::rename(&staging, path)?;
        Ok(())
    }
}

/// The peer this host belongs to, as the login writes it.
pub(crate) fn peer_from_env() -> String {
    std::env::var("KESSEL_HOST_PEER").unwrap_or_default()
}

/// Whether a peer can be put in a link: base64url (`[A-Za-z0-9_-]`), 8 to 64
/// characters. Anything else -- empty, a space, a control character -- is
/// refused rather than written into the listing.
pub(crate) fn valid_peer(peer: &str) -> bool {
    (8..=64).contains(&peer.len())
        && peer
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || byte == b'-' || byte == b'_')
}

fn hex(bytes: &[u8]) -> String {
    let mut out = String::with_capacity(bytes.len() * 2);
    for byte in bytes {
        // Two lowercase hex digits per byte; the charset is fixed, so the
        // formatting never fails.
        let _ = std::fmt::Write::write_fmt(&mut out, format_args!("{byte:02x}"));
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A path under the process's own temporary directory, unique per call so
    /// tests on different threads do not collide.
    fn scratch(name: &str) -> PathBuf {
        use std::sync::atomic::{AtomicU64, Ordering};
        static NEXT: AtomicU64 = AtomicU64::new(0);
        let unique = NEXT.fetch_add(1, Ordering::Relaxed);
        let dir = std::env::temp_dir().join(format!(
            "lowlat-share-{}-{unique}-{name}",
            std::process::id()
        ));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).expect("scratch dir");
        dir.join("share.json")
    }

    #[test]
    fn generated_secrets_are_eight_lowercase_hex_characters() {
        for _ in 0..16 {
            let secret = Share::generate();
            assert_eq!(secret.len(), SECRET_LEN, "{secret}");
            assert!(Share::valid(&secret), "{secret}");
        }
        // Two draws are overwhelmingly unlikely to agree.
        assert_ne!(Share::generate(), Share::generate());
    }

    #[test]
    fn only_eight_lowercase_hex_characters_are_valid() {
        assert!(Share::valid("01234567"));
        assert!(Share::valid("deadbeef"));
        assert!(!Share::valid(""));
        assert!(!Share::valid("0123456"));
        assert!(!Share::valid("012345678"));
        assert!(!Share::valid("0123456g"));
        assert!(!Share::valid("01234567 "));
        assert!(!Share::valid("DEADBEEF"));
        assert!(!Share::valid("0123456\u{e9}"));
    }

    #[test]
    fn only_base64url_peers_of_eight_to_sixty_four_characters_are_valid() {
        assert!(valid_peer("3MkV5c6JqRDVhjiNC5BUshzmquH"));
        assert!(valid_peer("abcdefgh"));
        assert!(valid_peer("ABCDEFGH"));
        assert!(valid_peer("01234567"));
        assert!(valid_peer("a_b-c_9Z"));
        assert!(valid_peer(&"a".repeat(64)));

        assert!(!valid_peer(""));
        assert!(!valid_peer("abcdefg")); // too short
        assert!(!valid_peer(&"a".repeat(65))); // too long
        assert!(!valid_peer("abcdefg "));
        assert!(!valid_peer("abcdefg!"));
        assert!(!valid_peer("abcdefg\n"));
        assert!(!valid_peer("abcédefg"));
        assert!(!valid_peer("abc+defg"));
        assert!(!valid_peer("abc/defg"));
        assert!(!valid_peer("abc=defg"));
    }

    #[test]
    fn the_link_names_the_peer_and_the_secret() {
        assert_eq!(
            Share::link("4242", "deadbeef"),
            "https://parsec.gg/g/4242/deadbeef/"
        );
    }

    #[test]
    fn a_disabled_or_malformed_share_advertises_nothing() {
        let mut share = Share {
            enabled: true,
            peer: "4242".to_string(),
            secret: "deadbeef".to_string(),
        };
        assert_eq!(share.advertised(), "deadbeef");
        share.enabled = false;
        assert_eq!(share.advertised(), "");
        share.enabled = true;
        share.secret = "not hex!".to_string();
        assert_eq!(share.advertised(), "");
    }

    #[test]
    fn the_state_carries_the_contract_keys() {
        let share = Share {
            enabled: true,
            peer: "4242".to_string(),
            secret: "deadbeef".to_string(),
        };
        assert_eq!(
            share.json(),
            serde_json::json!({
                "enabled": true,
                "peer": "4242",
                "secret": "deadbeef",
                "link": "https://parsec.gg/g/4242/deadbeef/",
            })
        );

        let off = Share::default();
        let json = off.json();
        assert_eq!(json["enabled"], serde_json::json!(false));
        assert_eq!(json["link"], serde_json::json!(""));
    }

    /// **The secret reaches the wire under the key the service reads.** Built
    /// through the daemon's own `advertisement`, so a change that dropped the
    /// field would fail here rather than only on a live listing.
    #[test]
    fn a_shared_host_advertises_its_secret_on_the_wire() {
        let share = Share {
            enabled: true,
            peer: "4242".to_string(),
            secret: "deadbeef".to_string(),
        };
        let frame = lowlat_kessel::message::envelope(
            "conn_update",
            &crate::advertisement("host", 4, 0, share.advertised()),
        )
        .expect("serialize");
        assert!(frame.contains(r#""secret":"deadbeef""#), "{frame}");

        // A host that is not sharing names no secret, and one whose secret is
        // malformed does not either.
        let off = Share::default();
        let frame = lowlat_kessel::message::envelope(
            "conn_update",
            &crate::advertisement("host", 4, 0, off.advertised()),
        )
        .expect("serialize");
        assert!(frame.contains(r#""secret":"""#), "{frame}");
    }

    #[test]
    fn a_persisted_share_round_trips_through_disk() {
        let path = scratch("round-trip");
        let share = Share {
            enabled: true,
            peer: "4242".to_string(),
            secret: "deadbeef".to_string(),
        };
        share.persist_to(&path).expect("persist");
        assert_eq!(Share::load_from(&path), share);

        // And the file is private to its owner.
        let mode = std::fs::metadata(&path)
            .expect("metadata")
            .permissions()
            .mode();
        assert_eq!(mode & 0o777, 0o600, "mode {mode:o}");

        let _ = std::fs::remove_dir_all(path.parent().expect("parent"));
    }

    #[test]
    fn a_missing_or_broken_file_loads_disabled() {
        let path = scratch("absent");
        let absent = path.clone();
        let _ = std::fs::remove_file(&absent);
        assert_eq!(Share::load_from(&absent), Share::default());

        let broken = scratch("broken");
        std::fs::write(&broken, b"{not json").expect("write");
        assert_eq!(Share::load_from(&broken), Share::default());

        // Enabled but with a secret that cannot be advertised is disabled.
        let stale = scratch("stale");
        std::fs::write(&stale, br#"{"enabled":true,"peer":"4242","secret":"nope"}"#)
            .expect("write");
        assert_eq!(Share::load_from(&stale), Share::default());

        for path in [&broken, &stale] {
            let _ = std::fs::remove_dir_all(path.parent().expect("parent"));
        }
    }

    #[test]
    fn enable_refuses_without_a_peer_and_invents_one_with_it() {
        // SAFETY: this is a test-controlled environment variable, and the
        // tests that touch it do not run concurrently with each other in a
        // way that matters because the value is read once here.
        unsafe {
            std::env::remove_var("KESSEL_HOST_PEER");
        }
        let mut share = Share::default();
        assert!(share.enable().is_err());
        assert!(!share.enabled);

        unsafe {
            std::env::set_var("KESSEL_HOST_PEER", "3MkV5c6JqRDVhjiNC5BUshzmquH");
        }
        assert!(share.enable().is_ok());
        assert!(share.enabled);
        assert_eq!(share.peer, "3MkV5c6JqRDVhjiNC5BUshzmquH");
        assert!(Share::valid(&share.secret));

        // A secret already present is kept rather than replaced.
        let kept = share.secret.clone();
        share.enable().expect("enable again");
        assert_eq!(share.secret, kept);

        share.disable();
        assert!(!share.enabled);
        share.rotate();
        assert_ne!(share.secret, kept);
        assert!(Share::valid(&share.secret));

        unsafe {
            std::env::remove_var("KESSEL_HOST_PEER");
        }
    }
}
