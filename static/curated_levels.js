/* Shared live/replay curated ladder. Only Save publishes draft rows. */
(function (root) {
  'use strict';
  const copy = (value) => JSON.parse(JSON.stringify(value));
  const sharedState = (context, shared) => ({ ...context,
    curated: copy(shared.curated), revision: shared.revision,
    saved_revision: shared.saved_revision, saved_at: shared.saved_at, note: shared.note,
    counts: { ...context.counts, ...shared.counts, auto: context.auto?.count || 0 },
  });
  class Editor {
    constructor() { this.state = null; this.latest = null; this.rows = []; this.unlocked = new Set(); }
    get dirty() { return !!this.state && JSON.stringify(this.rows) !== JSON.stringify(this.state.curated.items); }
    get conflict() { return this.dirty && this.latest?.saved_revision !== this.state?.saved_revision; }
    get canSave() { return !!this.state && !this.conflict && (this.dirty || !this.state.saved_at); }
    receive(state) {
      if (!state || state.mode !== 'saved') return;
      if (this.latest && state.saved_revision < this.latest.saved_revision) return;
      this.latest = copy(state);
      if (!this.dirty) this.accept(state);
    }
    receiveShared(state) {
      if (this.latest && state?.mode === 'saved') this.receive(sharedState(this.latest, state));
    }
    accept(state) {
      this.state = copy(state); this.latest = copy(state);
      this.rows = copy(state.curated.items); this.unlocked.clear();
    }
    discard() { if (this.latest) this.accept(this.latest); }
    validate(price, ignoreId = null) {
      if (!Number.isFinite(price) || price <= 0) throw new Error('Enter a valid level price.');
      const spot = this.latest?.spot;
      if (Number.isFinite(spot) && Math.abs(price - spot) > spot * 0.1) throw new Error('New or edited levels must be within 10% of spot.');
      if (this.rows.some((row) => row.id !== ignoreId && Math.abs(row.price - price) < 1)) throw new Error('Another level is less than 1 point away.');
    }
    add(price, tag = '') {
      this.validate(price);
      if (this.rows.length >= 40) throw new Error('At most 40 curated levels are allowed.');
      this.rows.push({ id: `m|${root.crypto.randomUUID()}`, price: Math.round(price * 100) / 100,
        tag: tag.trim().toUpperCase().slice(0, 8) || 'MAN', note: '', locked: false,
        origin: 'manual', origin_id: null, origin_price: null, depth: -1, touches: 0, major: false, source: 'curated', carry: true, edited: false });
      this.sort();
    }
    importRows(candidates) {
      let added = 0;
      for (const candidate of candidates) {
        if (this.rows.some((row) => row.id === candidate.id ||
          (row.origin_id && row.origin_id === candidate.origin_id) || Math.abs(row.price - candidate.price) < 1)) continue;
        this.validate(Number(candidate.price));
        if (this.rows.length >= 40) break;
        this.rows.push({ ...copy(candidate), source: 'curated', carry: true }); added += 1;
      }
      this.sort(); return added;
    }
    sort() { this.rows.sort((a, b) => a.price - b.price); }
    setPrice(id, price) {
      const row = this.rows.find((item) => item.id === id);
      if (!row || row.locked) throw new Error('Unlock the level before editing it.');
      this.validate(price, id); row.price = Math.round(price * 100) / 100;
      row.edited = row.origin === 'auto' && Math.abs(row.price - row.origin_price) > 0.001;
      this.sort();
    }
    setLocked(id, locked) {
      const row = this.rows.find((item) => item.id === id);
      if (!row) return;
      row.locked = locked; if (!locked) this.unlocked.add(id);
    }
    remove(id) {
      const row = this.rows.find((item) => item.id === id);
      if (row?.locked) throw new Error('Unlock the level before removing it.');
      this.rows = this.rows.filter((item) => item.id !== id);
    }
    payload() {
      if (!this.canSave) throw new Error(this.conflict ? 'Saved levels changed elsewhere. Discard your draft to reload.' : 'There are no changes to save.');
      return { items: copy(this.rows), saved_revision: this.state.saved_revision, unlocked_ids: [...this.unlocked] };
    }
  }
  if (typeof module === 'object' && module.exports) module.exports = { Editor, sharedState };
  else root.NiftyCuratedLevels = { Editor, sharedState };
})(typeof globalThis !== 'undefined' ? globalThis : this);
