//! Local consent for offers that signaling has not already authorized.
//!
//! An unanswered offer never gets a media socket or host credentials. One
//! request may wait at a time; excess requests are refused rather than queued
//! behind a dialog whose identity the operator may already have read.

use std::time::{Duration, Instant};

use lowlat_kessel::message::OfferRelay;

pub(crate) const TIMEOUT: Duration = Duration::from_secs(30);

#[derive(Debug)]
pub(crate) struct Pending {
    pub(crate) id: u64,
    pub(crate) attempt: String,
    pub(crate) to: String,
    pub(crate) uid: u32,
    pub(crate) label: String,
    until: Instant,
}

/// Whether an offer may begin without a local prompt.
///
/// **Sharing closes the one door that could be walked through.** A host that
/// advertises a secret is one a peer reaches with the link alone, and signaling
/// grants `skip_approval` to peers it considers already authorized; while an
/// invitation is live that grant must not be enough, or somebody who was only
/// ever handed a link would start a stream nobody at this machine agreed to.
/// The owner is still trusted -- they are the operator.
pub(crate) fn trusted(offer: &OfferRelay, sharing: bool) -> bool {
    // These fields come from authenticated signaling, never media messages.
    offer.is_owner || (offer.skip_approval && !sharing)
}

impl Pending {
    pub(crate) fn new(offer: &OfferRelay, uid: u32, now: Instant) -> Self {
        static NEXT: std::sync::OnceLock<std::sync::atomic::AtomicU64> = std::sync::OnceLock::new();
        let next = NEXT.get_or_init(|| {
            let epoch = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map_or(0, |time| {
                    u64::try_from(time.as_nanos()).unwrap_or(u64::MAX / 2)
                });
            std::sync::atomic::AtomicU64::new(epoch)
        });
        let name: String = offer
            .user
            .name
            .chars()
            .filter(|c| !c.is_control())
            .take(100)
            .collect();
        Self {
            id: next.fetch_add(1, std::sync::atomic::Ordering::Relaxed),
            attempt: offer.attempt_id.clone(),
            to: offer.from.clone(),
            uid,
            label: format!(
                "{} #{}",
                if name.is_empty() {
                    "Parsec user"
                } else {
                    &name
                },
                offer.user.id
            ),
            until: now + TIMEOUT,
        }
    }

    pub(crate) fn expired(&self, now: Instant, active: Option<u32>, tray: bool) -> bool {
        now >= self.until || active != Some(self.uid) || !tray
    }

    pub(crate) fn accepts(&self, id: u64, uid: u32, active: Option<u32>, now: Instant) -> bool {
        self.id == id && uid == self.uid && !self.expired(now, active, true)
    }

    pub(crate) fn state(&self) -> serde_json::Value {
        serde_json::json!({ "id": self.id, "label": self.label })
    }
}

pub(crate) fn decision(id: u64, allow: bool) -> Vec<u8> {
    serde_json::json!({ "approval": { "id": id, "allow": allow } })
        .to_string()
        .into_bytes()
}

pub(crate) fn read_decision(body: &[u8]) -> Option<(u64, bool)> {
    let value: serde_json::Value = serde_json::from_slice(body).ok()?;
    let approval = value.get("approval")?;
    Some((
        approval.get("id")?.as_u64()?,
        approval.get("allow")?.as_bool()?,
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn offer() -> OfferRelay {
        serde_json::from_value(serde_json::json!({
            "attempt_id": "one", "from": "peer",
            "data": { "creds": { "ice_ufrag": "abcdefgh", "ice_pwd": "abcdefghijklmnopqrstuv" } },
            "user": { "id": 123, "name": "Someone" }
        }))
        .expect("offer")
    }

    #[test]
    fn only_signaling_trust_or_ownership_skips_the_prompt() {
        let mut offer = offer();
        assert!(
            !trusted(&offer, false),
            "absent approval permission must require consent"
        );
        offer.skip_approval = true;
        assert!(trusted(&offer, false));
        offer.skip_approval = false;
        offer.is_owner = true;
        assert!(trusted(&offer, false));
    }

    /// **A live invitation always costs a local approval** for a peer who is
    /// not the owner, whatever signaling would otherwise grant.
    #[test]
    fn a_shared_host_prompts_a_non_owner_even_when_signaling_would_skip() {
        let mut offer = offer();
        offer.skip_approval = true;
        assert!(
            !trusted(&offer, true),
            "an invited guest must be approved locally"
        );
        // The owner is still the operator and is still trusted.
        offer.is_owner = true;
        assert!(trusted(&offer, true));
    }

    #[test]
    fn consent_is_bound_to_the_request_user_and_deadline() {
        let now = Instant::now();
        let request = Pending::new(&offer(), 1000, now);
        let replacement = Pending::new(&offer(), 1000, now);
        assert!(request.accepts(request.id, 1000, Some(1000), now));
        assert!(!replacement.accepts(request.id, 1000, Some(1000), now));
        assert!(!request.accepts(request.id, 1001, Some(1000), now));
        assert!(!request.accepts(request.id, 1000, Some(1001), now));
        assert!(!request.accepts(request.id, 1000, None, now));
        assert!(!request.accepts(request.id, 1000, Some(1000), now + TIMEOUT));
        assert!(request.expired(now, Some(1000), false));
    }

    #[test]
    fn malformed_decisions_never_approve() {
        assert_eq!(read_decision(&decision(42, true)), Some((42, true)));
        assert_eq!(read_decision(&decision(42, false)), Some((42, false)));
        for body in [
            br#"{"approval":{"id":42}}"#.as_slice(),
            br#"{"approval":{"id":42,"allow":"true"}}"#,
            b"{}",
        ] {
            assert_eq!(read_decision(body), None);
        }
    }
}
