import { useState } from 'react';
import {
  loginAccount,
  signupAccount,
  updatePreferredLanguage,
} from '../data/api';

const languageNames = { hi: 'हिंदी', en: 'English', hinglish: 'Hinglish' };

export default function SignInPage({ onAuthenticated }) {
  const [language, setLanguage] = useState('hi');
  const [isSignup, setIsSignup] = useState(false);
  const [fullName, setFullName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const speakLanguages = () => {
    if (!('speechSynthesis' in window)) return;
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance('हिंदी, English, Hinglish');
    utterance.lang = 'hi-IN';
    window.speechSynthesis.speak(utterance);
  };

  const handleSubmit = async (event) => {
    event.preventDefault();
    setBusy(true);
    setError('');
    try {
      const result = isSignup
        ? await signupAccount(fullName, email, password, language)
        : await loginAccount(email, password);
      if (!isSignup) result.user.preferred_language = language;
      await onAuthenticated(result);
      if (!isSignup) await updatePreferredLanguage(language);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="flex min-h-screen items-center justify-center bg-surface-100 p-4">
      <section className="w-full max-w-lg rounded-3xl bg-white p-6 shadow-lg sm:p-9">
        <div className="text-center">
          <div className="mx-auto flex h-16 w-16 items-center justify-center rounded-2xl bg-brand-600 text-3xl text-white" aria-hidden="true">
            📦
          </div>
          <h1 className="mt-4 text-3xl font-bold text-surface-900">Sanchay</h1>
          <p className="mt-1 text-surface-600">Simple stock. Clear decisions.</p>
        </div>

        <div className="mt-7">
          <div className="mb-2 flex items-center justify-between">
            <h2 className="font-semibold text-surface-800">Choose your language</h2>
            <button type="button" className="btn-secondary px-3 py-2" onClick={speakLanguages} aria-label="Read language choices aloud">
              🔊
            </button>
          </div>
          <div className="grid grid-cols-3 gap-2">
            {Object.entries(languageNames).map(([key, label]) => (
              <button
                type="button"
                key={key}
                aria-pressed={language === key}
                onClick={() => setLanguage(key)}
                className={`min-h-12 rounded-xl border-2 font-semibold ${
                  language === key
                    ? 'border-brand-600 bg-brand-50 text-brand-700'
                    : 'border-surface-200 text-surface-700'
                }`}
              >
                {label}
              </button>
            ))}
          </div>
        </div>

        <div className="mt-7 grid grid-cols-2 rounded-xl bg-surface-100 p-1" role="tablist" aria-label="Account action">
          <button
            type="button"
            role="tab"
            aria-selected={!isSignup}
            className={`rounded-lg py-3 font-semibold ${!isSignup ? 'bg-white shadow-sm' : 'text-surface-500'}`}
            onClick={() => { setIsSignup(false); setError(''); }}
          >
            Sign in
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={isSignup}
            className={`rounded-lg py-3 font-semibold ${isSignup ? 'bg-white shadow-sm' : 'text-surface-500'}`}
            onClick={() => { setIsSignup(true); setError(''); }}
          >
            Create account
          </button>
        </div>

        <form className="mt-5 space-y-3" onSubmit={handleSubmit}>
          {isSignup && (
            <>
              <label className="block text-sm font-medium text-surface-700" htmlFor="full-name">Your name</label>
              <input
                id="full-name"
                autoComplete="name"
                required
                minLength={2}
                maxLength={100}
                value={fullName}
                onChange={(event) => setFullName(event.target.value)}
                className="input-field min-h-14 w-full"
              />
            </>
          )}
          <label className="block text-sm font-medium text-surface-700" htmlFor="email">Email address</label>
          <input
            id="email"
            type="email"
            autoComplete="email"
            required
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            className="input-field min-h-14 w-full"
          />
          <label className="block text-sm font-medium text-surface-700" htmlFor="password">Password</label>
          <input
            id="password"
            type="password"
            autoComplete={isSignup ? 'new-password' : 'current-password'}
            minLength={isSignup ? 8 : undefined}
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            className="input-field min-h-14 w-full"
          />
          {isSignup && <p className="text-xs text-surface-500">Use at least 8 characters.</p>}
          <button type="submit" className="btn-primary min-h-14 w-full text-base" disabled={busy}>
            {busy ? 'Please wait…' : isSignup ? 'Create account' : 'Sign in'}
          </button>
        </form>

        {error && <p role="alert" className="mt-4 rounded-lg bg-red-50 p-3 text-sm text-red-800">{error}</p>}
      </section>
    </main>
  );
}
