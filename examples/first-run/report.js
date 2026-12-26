const args = process.argv.slice(2);
const at = args.indexOf("--name");
if (at < 0 || !args[at + 1]) {
  console.error("Usage: node report.js --name TEXT");
  process.exit(2);
}
const { greet } = require("./src/greet");
console.log(greet(args[at + 1]));
