// Fully fabricated IDs, ages and location; never a real field snapshot.
import { legacyGatewayFixture } from './network'
export function cloudFixture() {
  return { schema: 'network.topology.view.v1', site_id: 'test_site', publisher_id: 'publisher', publisher_epoch: 1, snapshot_seq: 1,
    captured_at_ms: 99000, server_received_at_ms: 100000, server_now_ms: 101000, server_residence_ms: 1000,
    freshness: 'recent', publisher_session_pending: false, source_clock_verified: true, transport_delay_known: true, topology: legacyGatewayFixture() }
}
