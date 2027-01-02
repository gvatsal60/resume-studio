/* jshint esversion: 11, node: true */
"use strict";

module.exports = [
  {
    files : [ "frontend/**/*.js" ],
    languageOptions : {
      ecmaVersion : 2022,
      sourceType : "script",
      globals : {
        document : "readonly",
        window : "readonly",
        localStorage : "readonly",
        fetch : "readonly",
        URL : "readonly",
        Blob : "readonly",
        console : "readonly",
      },
    },
    rules : {},
  },
];
