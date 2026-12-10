/**
 * `aither shop`, `aither install <product>`, `aither license add <file|text>`.
 *
 * The desktop products (Deep Research Studio, Saga, Agent Home) and the hosted one
 * (Iris), from the terminal:
 *
 *   aither shop                    list them: installed? licensed? what to do next
 *   aither shop <product>          open its shop page
 *   aither install <product>       launch-ready check; opens the shop / download page
 *   aither launch <product>        run an installed app (a CLI product such as Aither
 *                                  Hearth runs right here, in this terminal)
 *   aither install <product> --from <url|file>
 *                                  put the download from your purchase email into
 *                                  ~/.aither/apps/<product>/ (https only)
 *   aither license add <file|text|->
 *                                  save a purchased license to ~/.aither/license.json,
 *                                  where awdk's LicenseManager reads it
 *
 * Licensing is awdk's, not a second implementation: status and verification shell
 * out to `python -c` against `adk.licensing` (the same `is_pack_available` the apps
 * gate on). Without awdk the answer is "unknown" and a license is saved only after a
 * structural check, with the previous file kept as a backup -- never silently
 * replaced by something that does not verify.
 *
 * A product that ships as a CLI (Aither Hearth: awdk's `aither-hearth` console
 * script) names the arguments a launch passes (`launchArgs`: `serve --pair`). An
 * executable that only MAY carry the product (`adk`, which has `adk home` only in
 * recent awdk releases) counts as installed only when its `probeArgs` exit 0.
 *
 * The catalog mirrors AitherDesktop's core/products.py (the parity test there reads
 * this file).
 */
export declare const SHOP_BASE: string;
export interface ShopProduct {
    id: string;
    name: string;
    kind: 'local' | 'hosted';
    pack: string | null;
    executables: string[];
    /** executable -> the arguments a launch passes it (absent: none). */
    launchArgs?: Record<string, string[]>;
    /** executable -> arguments that must exit 0 before it counts as this product. */
    probeArgs?: Record<string, string[]>;
    /** Its output must be read (Hearth prints a pairing code): run it in a terminal. */
    console?: boolean;
    webUrl?: string;
    blurb: string;
}
export declare const SHOP_PRODUCTS: readonly ShopProduct[];
export declare function findProduct(id: string | undefined): ShopProduct | undefined;
export declare function shopUrl(p: ShopProduct): string;
export declare function appsDir(env?: NodeJS.ProcessEnv): string;
export declare function licensePath(env?: NodeJS.ProcessEnv): string;
export interface ShopDeps {
    env?: NodeJS.ProcessEnv;
    platform?: string;
    log?: (line: string) => void;
    /** Resolve an executable on PATH; null when absent. */
    which?: (name: string) => string | null;
    fileExists?: (path: string) => boolean;
    /** Run python with a script + stdin; returns {status, stdout}. */
    python?: (script: string, stdin: string) => {
        status: number | null;
        stdout: string;
    };
    openUrl?: (url: string) => void;
    fetchImpl?: typeof fetch;
    /** True when `file args...` exits 0 (the probe for an executable that MAY be the product). */
    probe?: (file: string, args: string[]) => boolean;
    /** Run an installed product in THIS terminal; returns its exit status. */
    run?: (file: string, args: string[]) => number | null;
}
export interface LaunchTarget {
    path: string;
    args: string[];
}
/** The executable and arguments a launch runs, or null. Hosted products are never installed. */
export declare function findLaunch(p: ShopProduct, deps?: ShopDeps): LaunchTarget | null;
export declare function findInstalled(p: ShopProduct, deps?: ShopDeps): string | null;
/** pack -> licensed, or null when awdk cannot answer (not installed / crashed). */
export declare function packStatus(packs: string[], deps?: ShopDeps): Record<string, boolean> | null;
export type ProductAction = 'open' | 'launch' | 'install' | 'shop';
export interface ProductRow {
    product: ShopProduct;
    installedPath: string | null;
    licensed: boolean | null;
    action: ProductAction;
}
/** Same rule as AitherDesktop core/products.py product_status(). */
export declare function actionFor(p: ShopProduct, installedPath: string | null, licensed: boolean | null): ProductAction;
export declare function productRows(deps?: ShopDeps): ProductRow[];
export declare function runShopCommand(args: string[], deps?: ShopDeps): number;
/** True when `aither install <x>` names a product (else the sovereign install runs). */
export declare function isProductInstall(args: string[]): boolean;
export declare function runProductInstall(args: string[], deps?: ShopDeps): Promise<number>;
/** True when `aither launch <x>` names a product. */
export declare function isProductLaunch(args: string[]): boolean;
/**
 * Run an installed product. This command already has a terminal, so a CLI product
 * (Hearth: `aither-hearth serve --pair`) runs right here and prints its pairing
 * code; Ctrl+C stops it. Hosted opens its page; not installed goes where
 * `aither install` goes (the download or the shop).
 */
export declare function runProductLaunch(args: string[], deps?: ShopDeps): Promise<number>;
export interface Envelope {
    payload: string;
    signature: string;
}
/**
 * Accept every shape a buyer can hold: the base64 key from the email, the
 * {payload, signature} JSON (license.json itself), or an order/login JSON that
 * carries it under `license_key` / `license`.
 */
export declare function parseLicenseText(text: string): Envelope | null;
export interface VerifyResult {
    verified: boolean | null;
    tier?: string;
    packs?: string[];
}
export declare function verifyEnvelope(env: Envelope, deps?: ShopDeps): VerifyResult;
export declare function runLicenseCommand(args: string[], deps?: ShopDeps, readStdin?: () => string): number;
