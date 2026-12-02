ALTER TABLE core.river_towns
    ADD COLUMN river_arm text CHECK (river_arm IN
        ('brazo_de_mompox', 'brazo_de_loba')),
    ADD COLUMN aliases text[] NOT NULL DEFAULT '{}';
