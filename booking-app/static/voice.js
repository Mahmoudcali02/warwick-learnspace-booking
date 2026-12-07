/* Optional voice input for the chat. The browser turns speech into text (it asks for the microphone first),
   the text is put in the message box and sent like a typed message. Nothing is shown if the browser cannot listen. */
(function () {
  var Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  var button = document.getElementById("chat-mic");
  var input = document.getElementById("chat-message");
  if (!Recognition || !button || !input) { return; }
  var note = document.getElementById("mic-note");
  button.hidden = false;
  if (note) { note.hidden = false; }
  var listening = false, recogniser = null;

  function stop() { listening = false; button.classList.remove("on"); button.setAttribute("aria-pressed", "false"); }

  button.addEventListener("click", function () {
    if (listening && recogniser) { recogniser.stop(); return; }
    recogniser = new Recognition();
    recogniser.lang = "en-GB";
    recogniser.interimResults = true;
    recogniser.maxAlternatives = 1;
    recogniser.onstart = function () {
      listening = true; button.classList.add("on"); button.setAttribute("aria-pressed", "true");
      input.placeholder = "Listening...";
    };
    recogniser.onresult = function (event) {
      var text = "";
      for (var i = 0; i < event.results.length; i++) { text += event.results[i][0].transcript; }
      input.value = text.slice(0, 300);
      if (event.results[event.results.length - 1].isFinal && text.trim()) {
        stop();
        if (input.form.requestSubmit) { input.form.requestSubmit(); } else { input.form.submit(); }
      }
    };
    recogniser.onerror = function (event) {
      stop();
      input.placeholder = event.error === "not-allowed" ? "Microphone blocked. Type your request instead." : "Could not hear that. Try again or type.";
    };
    recogniser.onend = stop;
    recogniser.start();
  });
})();
