/**
 * `aither wallet [--ledger N] [--json]` — your Aitherium wallet from the terminal.
 *
 * Reads GET <gateway>/v1/wallet (and /v1/wallet/ledger) with the saved token from
 * ~/.aither/auth.json: balance, lifetime bought/earned/granted/spent, recent
 * activity, and how to buy more (card shop, or x402 USDC for an agent with a
 * wallet). The same answer as the workspace, `adk wallet` and the MCP
 * `wallet_status` tool, because they all read the same ACTA ledger.
 */
export declare const WALLET_GATEWAY: string;
export interface WalletDeps {
    token?: () => string | null;
    fetchJson?: (url: string, token: string) => Promise<{
        status: number;
        body: any;
    }>;
    print?: (line: string) => void;
}
export declare function runWalletCommand(args: string[], deps?: WalletDeps): Promise<number>;
