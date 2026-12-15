ALTER TABLE v2_bitemporal_events ADD COLUMN contract_version INTEGER NOT NULL DEFAULT 1 CHECK (contract_version >= 1);
ALTER TABLE v2_bitemporal_events ADD COLUMN claim_kind TEXT CHECK (claim_kind IS NULL OR claim_kind IN ('user_assertion','assistant_utterance','accepted_proposal'));
ALTER TABLE v2_bitemporal_events ADD COLUMN polarity TEXT CHECK (polarity IS NULL OR polarity IN ('affirm','negate','hedge'));
ALTER TABLE v2_bitemporal_events ADD COLUMN epistemic TEXT CHECK (epistemic IS NULL OR epistemic IN ('asserted','reported','hypothetical','uncertain'));
ALTER TABLE v2_bitemporal_events ADD COLUMN stance TEXT CHECK (stance IS NULL OR stance IN ('literal','non_literal','fiction'));
ALTER TABLE v2_bitemporal_events ADD COLUMN predicate_class TEXT CHECK (predicate_class IS NULL OR predicate_class IN ('residence','commute','travel_booking','travel_trip','work','education','health','diet','routine_hobby','relationship','pet','identity_profile','purchase_tool','media_event','finance_admin','assistant_directive','unclassified'));
ALTER TABLE v2_bitemporal_events ADD COLUMN slot_key TEXT;
ALTER TABLE v2_bitemporal_events ADD COLUMN slot_owner TEXT;
ALTER TABLE v2_bitemporal_events ADD COLUMN scope_key TEXT;
ALTER TABLE v2_bitemporal_events ADD COLUMN value_key TEXT;
ALTER TABLE v2_bitemporal_events ADD COLUMN update_intent TEXT CHECK (update_intent IS NULL OR update_intent IN ('assert','update','add','correct','cancel','revoke'));
ALTER TABLE v2_bitemporal_events ADD COLUMN time_precision TEXT CHECK (time_precision IS NULL OR time_precision IN ('exact','approx','ongoing','recurring','unknown'));
CREATE TRIGGER IF NOT EXISTS v2_claim_contract BEFORE INSERT ON v2_bitemporal_events
WHEN NEW.contract_version >= 2 AND (
    NEW.modality NOT IN ('occurred','state','preference','commitment','plan')
    OR NEW.claim_kind IS NULL OR NEW.polarity IS NULL OR NEW.epistemic IS NULL OR NEW.stance IS NULL
    OR NEW.predicate_class IS NULL OR NEW.slot_owner IS NULL OR NEW.scope_key IS NULL
    OR NEW.update_intent IS NULL OR NEW.time_precision IS NULL
    OR (NEW.claim_kind='assistant_utterance') != (NEW.speaker='assistant')
    OR (NEW.slot_key IS NOT NULL AND NEW.value_key IS NULL))
BEGIN SELECT RAISE(ABORT,'invalid multidimensional contract'); END;
CREATE INDEX IF NOT EXISTS v2_slot_clock ON v2_bitemporal_events(role,subject,slot_key,slot_owner,scope_key,recorded_from)
WHERE contract_version>=2 AND slot_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS v2_class_clock ON v2_bitemporal_events(role,predicate_class,recorded_from) WHERE contract_version>=2;
ALTER TABLE v2_watermarks ADD COLUMN last_recorded INTEGER;
ALTER TABLE v2_watermarks ADD COLUMN lean_sessions TEXT NOT NULL DEFAULT '{}';
CREATE TABLE IF NOT EXISTS v2_cue_links (
    role TEXT NOT NULL, event_id TEXT NOT NULL, axis TEXT NOT NULL, cue_key TEXT NOT NULL, cue_role TEXT NOT NULL,
    PRIMARY KEY(role,event_id,axis,cue_key),
    FOREIGN KEY(role,event_id) REFERENCES v2_bitemporal_events(role,event_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS v2_cue_lookup ON v2_cue_links(role,axis,cue_key,event_id);
CREATE TABLE IF NOT EXISTS v2_claim_evidence (
    role TEXT NOT NULL, claim_event_id TEXT NOT NULL, evidence_event_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('proposal','corrects','cancels')), CHECK(claim_event_id!=evidence_event_id),
    PRIMARY KEY(role,claim_event_id,evidence_event_id,kind),
    FOREIGN KEY(role,claim_event_id) REFERENCES v2_bitemporal_events(role,event_id) ON DELETE CASCADE,
    FOREIGN KEY(role,evidence_event_id) REFERENCES v2_bitemporal_events(role,event_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS v2_evidence_back ON v2_claim_evidence(role,evidence_event_id);
CREATE TRIGGER IF NOT EXISTS v2_cue_links_no_update BEFORE UPDATE ON v2_cue_links
BEGIN SELECT RAISE(ABORT,'immutable attachment'); END;
CREATE TRIGGER IF NOT EXISTS v2_cue_links_no_replace BEFORE INSERT ON v2_cue_links
WHEN EXISTS (SELECT 1 FROM v2_cue_links WHERE role=NEW.role AND event_id=NEW.event_id AND axis=NEW.axis AND cue_key=NEW.cue_key)
BEGIN SELECT RAISE(ABORT,'immutable attachment'); END;
CREATE TRIGGER IF NOT EXISTS v2_cue_links_no_delete BEFORE DELETE ON v2_cue_links
WHEN EXISTS (SELECT 1 FROM v2_bitemporal_events WHERE role=OLD.role AND event_id=OLD.event_id)
BEGIN SELECT RAISE(ABORT,'remove the governed parent'); END;
CREATE TRIGGER IF NOT EXISTS v2_claim_evidence_no_update BEFORE UPDATE ON v2_claim_evidence
BEGIN SELECT RAISE(ABORT,'immutable attachment'); END;
CREATE TRIGGER IF NOT EXISTS v2_claim_evidence_no_replace BEFORE INSERT ON v2_claim_evidence
WHEN EXISTS (SELECT 1 FROM v2_claim_evidence WHERE role=NEW.role AND claim_event_id=NEW.claim_event_id AND evidence_event_id=NEW.evidence_event_id AND kind=NEW.kind)
BEGIN SELECT RAISE(ABORT,'immutable attachment'); END;
CREATE TRIGGER IF NOT EXISTS v2_claim_evidence_no_delete BEFORE DELETE ON v2_claim_evidence
WHEN EXISTS (SELECT 1 FROM v2_bitemporal_events WHERE role=OLD.role AND event_id=OLD.claim_event_id)
 AND EXISTS (SELECT 1 FROM v2_bitemporal_events WHERE role=OLD.role AND event_id=OLD.evidence_event_id)
BEGIN SELECT RAISE(ABORT,'remove the governed parent'); END;
