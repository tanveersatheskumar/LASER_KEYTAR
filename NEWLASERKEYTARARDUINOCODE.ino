/*
  ============================================================================
  LaserKeytar.ino
  ============================================================================

  Firmware for an ESP32-based Laser Keytar controller.

  This firmware NEVER sends MIDI. It only reads sensors/buttons/pot and
  emits a simple newline-terminated ASCII protocol over USB serial. A
  companion Python program (laser_keytar.py) reads this protocol and
  converts it into real MIDI messages.

  --------------------------------------------------------------------------
  HARDWARE
  --------------------------------------------------------------------------
  8x BPW34 photodiodes  -> laser "strings" (analog inputs, hysteresis)
  8x push buttons        -> INPUT_PULLUP, active LOW
  1x potentiometer       -> volume control (analog input)

  --------------------------------------------------------------------------
  SERIAL PROTOCOL (115200 baud, one command per line, newline terminated)
  --------------------------------------------------------------------------
  READY                 sent once at boot
  ON <note>             laser beam broken   (note = 60,62,64,65,67,69,71,72)
  OFF <note>            laser beam restored
  OCT_UP / OCT_DOWN     octave button pressed
  KEY_UP / KEY_DOWN     key-shift button pressed
  MAJOR / MINOR         chord-mode button pressed
  INST                  instrument-change button pressed
  SUSTAIN               sustain button pressed
  VOL <0-127>           potentiometer value changed (>= 2 counts)
  PANIC                 emergency "all notes off" gesture
                         (hold Octave Up + Octave Down together)

  ============================================================================
*/
//#include "BluetoothSerial.h"

//BluetoothSerial Serial;

#include <Arduino.h>

// ============================================================================
// CONFIGURATION
// ============================================================================

// Hysteresis thresholds for laser beam detection (12-bit ADC, 0-4095).
static const uint16_t THRESHOLD_ON  = 2500;//from 2000 to 1500//changing from 2500 to 2000 // beam considered BROKEN above this
static const uint16_t THRESHOLD_OFF = 2000; //from 2000 to 1500// beam considered RESTORED below this

// Debounce timing, in milliseconds.
static const uint16_t STRING_DEBOUNCE_MS = 8;    // laser strings (fast, low latency)
static const uint16_t BUTTON_DEBOUNCE_MS = 30;   // mechanical push buttons
static const uint16_t PANIC_HOLD_MS      = 800;  // hold time for panic gesture

// Volume reporting.
static const uint8_t VOLUME_CHANGE_THRESHOLD = 2; // minimum delta before sending VOL
static const uint8_t VOLUME_SAMPLE_COUNT     = 8;  // moving-average window size

// Sensor/control counts.
static const uint8_t NUM_STRINGS = 8;
static const uint8_t NUM_BUTTONS = 8;

// ============================================================================
// PIN ASSIGNMENTS
// ============================================================================

// Laser string photodiode inputs (analog).
// NOTE: GPIO34-39 are input-only pins with no internal pull resistors, which
// is fine here since the photodiode circuit provides its own bias network.
// GPIO25/26 are ADC2 channels; this is safe because the firmware never uses
// Wi-Fi (ADC2 conflicts with the Wi-Fi driver when it is active).
static const uint8_t STRING_PINS[NUM_STRINGS] = {32, 33, 34, 35, 15, 39, 25, 26};

// MIDI note numbers reported for each string (C major scale, C4-C5).
static const uint8_t STRING_NOTES[NUM_STRINGS] = {60, 62, 64, 65, 67, 69, 71, 72};

// Push buttons (active LOW, INPUT_PULLUP).
static const uint8_t PIN_OCT_UP   = 13;
static const uint8_t PIN_OCT_DOWN = 14;
static const uint8_t PIN_INST     = 27;
static const uint8_t PIN_SUSTAIN  = 18;
static const uint8_t PIN_MAJOR    = 19;
static const uint8_t PIN_MINOR    = 21;
static const uint8_t PIN_KEY_UP   = 22;
static const uint8_t PIN_KEY_DOWN = 23;

// Potentiometer (analog input, ADC2 channel - safe, no Wi-Fi in use).
static const uint8_t PIN_POT = 4;

// ============================================================================
// DATA STRUCTURES
// ============================================================================

// State for a single laser-string photodiode, including hysteresis and
// software debouncing.
struct LaserString {
  uint8_t pin;
  uint8_t note;
  bool confirmedBroken;      // debounced, "official" beam state
  bool pendingState;         // candidate state currently being debounced
  unsigned long pendingSince; // millis() timestamp when pendingState was set
};

// State for a single momentary push button, including software debouncing.
struct ButtonInput {
  uint8_t pin;
  const char *command;       // serial command sent on press
  bool stableState;          // debounced logical level (HIGH = released)
  bool lastReadState;        // last raw digitalRead() value
  unsigned long lastChangeTime; // millis() timestamp of last raw change
};

// ============================================================================
// GLOBAL STATE
// ============================================================================

LaserString strings[NUM_STRINGS];
ButtonInput buttons[NUM_BUTTONS];

// Moving-average filter state for the potentiometer.
uint16_t potSamples[VOLUME_SAMPLE_COUNT];
uint8_t potSampleIndex  = 0;
uint8_t potFilledCount  = 0;
uint32_t potSampleSum   = 0;
int16_t lastVolumeSent  = -1; // -1 forces the first reading to always be sent

// ============================================================================
// FUNCTION PROTOTYPES
// ============================================================================

void initStrings();
void initButtons();
void readStrings();
void readButtons();
void readVolume();
void checkPanicCombo();

void sendNoteOn(uint8_t note);
void sendNoteOff(uint8_t note);
void sendCommand(const char *cmd);
void sendVolume(uint8_t value);

// ============================================================================
// SETUP
// ============================================================================

void setup() {
  Serial.begin(115200);
  //Serial.begin("Laser Keytar");
  delay(200); // give the USB-serial bridge time to settle after power-up

  analogReadResolution(12); // all analog reads are 0-4095

  initStrings();
  initButtons();
  Serial.println("READY");
  //Serial.println("READY");
}

// ============================================================================
// MAIN LOOP
// ============================================================================

void loop() {
  checkPanicCombo();
  readStrings();
  readButtons();
 readVolume();//WHEN CONNECTING VOLUME TURN IT ON
}

// ============================================================================
// INITIALIZATION HELPERS
// ============================================================================

// Configure the LaserString array from the pin/note lookup tables.
void initStrings() {
  for (uint8_t i = 0; i < NUM_STRINGS; i++) {
    strings[i].pin = STRING_PINS[i];
    strings[i].note = STRING_NOTES[i];
    strings[i].confirmedBroken = false;
    strings[i].pendingState = false;
    strings[i].pendingSince = 0;
    pinMode(strings[i].pin, INPUT);
  }
}

// Configure the ButtonInput array with pins/commands and enable pull-ups.
void initButtons() {
  const uint8_t pins[NUM_BUTTONS] = {
    PIN_OCT_UP, PIN_OCT_DOWN, PIN_INST, PIN_SUSTAIN,
    PIN_MAJOR, PIN_MINOR, PIN_KEY_UP, PIN_KEY_DOWN
  };
  const char *commands[NUM_BUTTONS] = {
    "OCT_UP", "OCT_DOWN", "INST", "SUSTAIN",
    "MAJOR", "MINOR", "KEY_UP", "KEY_DOWN"
  };

  for (uint8_t i = 0; i < NUM_BUTTONS; i++) {
    buttons[i].pin = pins[i];
    buttons[i].command = commands[i];
    buttons[i].stableState = HIGH;   // HIGH = not pressed (pull-up)
    buttons[i].lastReadState = HIGH;
    buttons[i].lastChangeTime = 0;
    pinMode(buttons[i].pin, INPUT_PULLUP);
  }
}

// ============================================================================
// LASER STRING READING (hysteresis + debounce)
// ============================================================================

void readStrings() {
  unsigned long now = millis();

  for (uint8_t i = 0; i < NUM_STRINGS; i++) {
    LaserString &s = strings[i];
    uint16_t raw = analogRead(s.pin);

    // Determine the state the hysteresis window "wants" us to be in.
    bool desiredState = s.confirmedBroken;
    if (!s.confirmedBroken && raw < THRESHOLD_ON) {
      desiredState = true;  // beam just broken
    } else if (s.confirmedBroken && raw > THRESHOLD_OFF) {
      desiredState = false; // beam just restored
    }

    if (desiredState != s.confirmedBroken) {
      // A transition is being requested - debounce it in time.
      if (desiredState != s.pendingState) {
        s.pendingState = desiredState;
        s.pendingSince = now;
      } else if ((now - s.pendingSince) >= STRING_DEBOUNCE_MS) {
        s.confirmedBroken = desiredState;
        if (s.confirmedBroken) {
          sendNoteOn(s.note);
        } else {
          sendNoteOff(s.note);
        }
      }
    } else {
      // No transition requested - keep the pending timer in sync so a
      // brief noise spike doesn't leave a stale debounce timer armed.
      s.pendingState = s.confirmedBroken;
    }
  }
}

// ============================================================================
// BUTTON READING (debounce, one command per press)
// ============================================================================

void readButtons() {
  unsigned long now = millis();

  for (uint8_t i = 0; i < NUM_BUTTONS; i++) {
    ButtonInput &b = buttons[i];
    bool reading = digitalRead(b.pin);

    if (reading != b.lastReadState) {
      // Raw level changed - restart the debounce timer.
      b.lastChangeTime = now;
      b.lastReadState = reading;
    }

    if ((now - b.lastChangeTime) > BUTTON_DEBOUNCE_MS) {
      if (reading != b.stableState) {
        b.stableState = reading;
        if (b.stableState == LOW) { // pressed edge (active LOW)
          sendCommand(b.command);
        }
      }
    }
  }
}

// ============================================================================
// PANIC GESTURE
// ============================================================================
// No dedicated physical button exists for PANIC in the wiring spec, so it
// is triggered by holding Octave Up AND Octave Down together for
// PANIC_HOLD_MS. This runs independently of readButtons() debounce logic.

void checkPanicCombo() {
  static bool comboWasActive = false;
  static bool panicLatched = false;
  static unsigned long panicHoldStart = 0;

  bool octUpPressed = (digitalRead(PIN_OCT_UP) == LOW);
  bool octDownPressed = (digitalRead(PIN_OCT_DOWN) == LOW);
  bool comboActive = octUpPressed && octDownPressed;

  if (comboActive) {
    if (!comboWasActive) {
      panicHoldStart = millis();
      panicLatched = false;
    }
    if (!panicLatched && (millis() - panicHoldStart) >= PANIC_HOLD_MS) {
      sendCommand("PANIC");
      panicLatched = true;
    }
  } else {
    panicLatched = false;
  }

  comboWasActive = comboActive;
}

// ============================================================================
// VOLUME READING (moving average + change threshold)
// ============================================================================

void readVolume() {
  uint16_t raw = analogRead(PIN_POT);

  // Rolling sum moving-average filter to smooth out ADC jitter.
  potSampleSum -= potSamples[potSampleIndex];
  potSamples[potSampleIndex] = raw;
  potSampleSum += raw;
  potSampleIndex = (potSampleIndex + 1) % VOLUME_SAMPLE_COUNT;
  if (potFilledCount < VOLUME_SAMPLE_COUNT) {
    potFilledCount++;
  }

  uint16_t averaged = potSampleSum / potFilledCount;
  uint8_t mapped = (uint8_t)map(averaged, 0, 4095, 0, 127);

  if (lastVolumeSent < 0 ||
      abs((int16_t)mapped - lastVolumeSent) >= (int16_t)VOLUME_CHANGE_THRESHOLD) {
    lastVolumeSent = mapped;
    sendVolume(mapped);
  }
}

// ============================================================================
// SERIAL OUTPUT HELPERS
// ============================================================================

void sendNoteOn(uint8_t note) {
  Serial.print("ON ");
  Serial.println(note);
}

void sendNoteOff(uint8_t note) {
  Serial.print("OFF ");
  Serial.println(note);
}

void sendCommand(const char *cmd) {
  Serial.println(cmd);
}

void sendVolume(uint8_t value) {
  Serial.print("VOL ");
  Serial.println(value);
}
