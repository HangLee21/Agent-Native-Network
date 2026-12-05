export interface Transmission { origin: string; dst: string; path: string[]; status: string; relays?: string[]; streams?: FlowTransmission[] }

export interface FlowTransmission extends Transmission { flowIndex: number; observationKey: string; observations: { id: string; kind: 'source_accepted' | 'destination_received' }[]; expectedPairs?: [string, string][]; phaseIndex?: number; packetPhase?: number; phaseValidUntil?: number; motionSuppressed?: boolean }
