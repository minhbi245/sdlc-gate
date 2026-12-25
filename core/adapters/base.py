class Adapter:
    name = ""

    def detect(self, root):
        raise NotImplementedError

    def check(self, root):
        raise NotImplementedError

    def describe(self):
        raise NotImplementedError


class Reviewer(Adapter):
    family = ""

    def run(self, prompt, schema, model, effort, minutes):
        raise NotImplementedError
