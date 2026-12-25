function greet(name) {
  return "Name: " + name.trim().split(" ")[0];
}

module.exports = { greet };
