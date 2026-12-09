CREATE TABLE memory_speech_refs (
    role TEXT NOT NULL, ref TEXT NOT NULL, PRIMARY KEY(role,ref)
) WITHOUT ROWID;
CREATE INDEX evidence_speech_time ON versions(role, julianday(json_extract(value,'$.at')))
    WHERE collection='evidence';
