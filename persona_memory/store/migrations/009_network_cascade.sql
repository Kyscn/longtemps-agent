CREATE TABLE memory_links_v9 (
    src_id INTEGER NOT NULL REFERENCES memory_nodes(node_id) ON DELETE CASCADE,
    dst_id INTEGER NOT NULL REFERENCES memory_nodes(node_id) ON DELETE CASCADE,
    vis_code INTEGER NOT NULL, edge_code INTEGER NOT NULL, weight REAL NOT NULL DEFAULT 0.8,
    valid_from TEXT, valid_to TEXT, evidence_ref TEXT,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
    PRIMARY KEY(src_id,dst_id,edge_code)
) WITHOUT ROWID;
INSERT INTO memory_links_v9 (src_id,dst_id,vis_code,edge_code,weight,valid_from,valid_to,evidence_ref,created_at,updated_at)
SELECT src_id,dst_id,vis_code,edge_code,weight,valid_from,valid_to,evidence_ref,created_at,updated_at FROM memory_links;
DROP TABLE memory_links;
ALTER TABLE memory_links_v9 RENAME TO memory_links;
CREATE INDEX IF NOT EXISTS idx_memory_links_out ON memory_links(src_id,vis_code,weight DESC,dst_id,edge_code);
CREATE INDEX IF NOT EXISTS idx_memory_links_in ON memory_links(dst_id,vis_code,weight DESC,src_id,edge_code);
