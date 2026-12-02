export function supportsRecording(asset) {
  if (!asset.rights_verified || !asset.technical_verified ||
      !/^[a-f0-9]{64}$/.test(asset.id) || asset.path !== 'audio/' + asset.id + '.wav') return false;
  if (asset.instrument === 'bansuri') return asset.kind === 'composition' && asset.license === 'Public domain';
  return ['rain', 'ocean', 'river', 'forest'].includes(asset.instrument) &&
    asset.kind === 'nature' && asset.license === 'CC0-1.0' && Boolean(asset.evidence?.preview_sha256);
}

// The deployed Worker forwards the prompt intact. Manual jobs carry their
// recording IDs on a final line which the runner removes before normalisation.
export function generationPayload(data) {
  const {recordings, ...payload} = data;
  if (!recordings || !Object.keys(recordings).length) return payload;
  payload.prompt += '\nAuraluna recordings: ' + JSON.stringify(recordings);
  if (payload.prompt.length > 2000) throw Error('Shorten the description to leave room for the selected recordings.');
  return payload;
}
