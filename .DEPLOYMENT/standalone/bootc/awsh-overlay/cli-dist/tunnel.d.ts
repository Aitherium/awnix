/**
 * Cloudflare Tunnel + DNS CLI commands.
 *
 * Usage:
 *   aither tunnel list                         List all ingress routes
 *   aither tunnel add <subdomain> [service]    Add route (default: veil-lb:3000)
 *   aither tunnel remove <subdomain>           Remove route
 *   aither tunnel status                       Show tunnel health
 *   aither dns add <subdomain>                 Create CNAME
 *   aither dns remove <subdomain>              Delete CNAME
 */
export declare function handleTunnelCommand(args: string[]): Promise<void>;
export declare function handleDnsCommand(args: string[]): Promise<void>;
