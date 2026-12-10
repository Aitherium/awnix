/**
 * Product scaffolding and deployment CLI commands.
 *
 * Commands:
 *   aither products init --name=MyProduct --port=8902 --category=business_agent
 *   aither products deploy --name=myproduct --subdomain=myproduct
 *   aither products list
 */
import type { CommandHandler } from './commands.js';
export declare const productsInit: CommandHandler;
export declare const productsDeploy: CommandHandler;
export declare const productsList: CommandHandler;
