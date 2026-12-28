// Lab formulas. Mirror of core/network_load.py and core/test_mode.py; tests/test_courses.py compares the two,
// and the page compares itself with values the build took from core before it shows a lab.
'use strict';
const Labs = {
  svFrameBytes(channels, asdus, svidLen, vlan, prp) {
    return 15 + asdus * (27 + svidLen + 8 * channels) + 48 - (vlan ? 0 : 4) - (prp ? 0 : 6);
  },
  svMbps(rate, asdus, channels, svidLen, vlan, prp) {
    return Labs.svFrameBytes(channels, asdus, svidLen, vlan, prp) * 8 * (rate / asdus) / 1e6;
  },
  streamsPerLink(mbps, link, limit) {
    return Math.floor(link * limit / mbps + 1e-9);
  },
  // golden: [[rate, asdus, channels, svidLen, vlan, prp, mbps, streams], ...] computed by core
  selfCheck(golden, link, limit) {
    return golden.every(g => {
      const m = Labs.svMbps(g[0], g[1], g[2], g[3], g[4], g[5]);
      return Math.abs(m - g[6]) < 1e-6 && Labs.streamsPerLink(m, link, limit) === g[7];
    });
  },
  // behaviour: [function runs, outputs operate, data with test=false, data with test=true, sends]
  BEH: {
    'on': [true, true, 'valid', 'invalid', 'q.test=false'],
    'on-blocked': [true, false, 'valid', 'invalid', 'q.test=false'],
    'test': [true, true, 'valid', 'valid', 'q.test=true'],
    'test/blocked': [true, false, 'valid', 'valid', 'q.test=true'],
    'off': [false, false, 'not processed', 'not processed', 'q.validity=invalid']
  },
  // real, simulated: the copy's test flag, or null when that copy is not on the network
  receive(beh, simOn, real, simulated) {
    const [runs, outputs, plain, flagged, sends] = Labs.BEH[beh];
    const source = simOn && simulated !== null ? 'simulated' : real !== null ? 'real' : null;
    if (!source) return {source, data: null, acts: false, contact: false, sends};
    const data = (source === 'simulated' ? simulated : real) ? flagged : plain, acts = runs && data === 'valid';
    return {source, data, acts, contact: acts && outputs, sends};
  },
  svUsed(relay, mu) {
    return relay !== 'off' && mu !== 'off' && relay.startsWith('test') === mu.startsWith('test');
  },
  testCheck(golden, sv) {
    return golden.every(g => { const r = Labs.receive(g[0], g[1], g[2], g[3]);
      return r.source === g[4] && r.data === g[5] && r.acts === g[6] && r.contact === g[7] && r.sends === g[8]; })
      && sv.every(x => Labs.svUsed(x[0], x[1]) === x[2]);
  }
};
if (typeof module !== 'undefined') module.exports = Labs;
