// Lab formulas. Mirror of core/network_load.py; tests/test_courses.py compares the two,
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
  }
};
if (typeof module !== 'undefined') module.exports = Labs;
