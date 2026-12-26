const test = require("node:test");
const assert = require("node:assert");
const { greet } = require("../src/greet");

test("prints a single name", () => {
  assert.strictEqual(greet("Red"), "Name: Red");
});
