'use strict';

// A request this app will not carry out: the HTTP status to answer with, a short code the caller
// can act on, and a sentence a person can read. Anything else thrown is a fault in the app.
class Refusal extends Error {
  constructor(status, code, message, headers = {}) {
    super(message);
    this.name = 'Refusal';
    this.status = status;
    this.code = code;
    this.headers = headers;
  }
}

module.exports = { Refusal };
