// A made-up model: it knows an answer when the prompt says the words for it. No network, no key. With MODEL_DOWN it
// gives no answer at all, as a service does that is down or that does not know the key.
const answers = require('./answers.json');

module.exports = class Table {
  id() {
    return 'made-up-model';
  }

  async callApi(prompt, context) {
    if (process.env.MODEL_DOWN) {
      return { error: 'The service is down.' };
    }
    const found = answers.find((item) => item.question === context.vars.question);
    return { output: found && prompt.includes(found.needs) ? found.answer : 'I do not know that.' };
  }
};
