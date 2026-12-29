import { useState } from 'react';
import { saveOnboardingProfile } from '../data/api';

const steps = [
  {
    title: 'What business do you do?',
    options: [
      ['KIRANA_GROCERY', '🛒', 'Kirana / Grocery'],
      ['WHOLESALE_MANDI_GRAIN', '🌾', 'Wholesale Mandi / Grain'],
      ['MEDICAL_PHARMA', '💊', 'Medical / Pharma'],
      ['ELECTRONICS_PARTS', '🔌', 'Electronics / Parts'],
      ['CLOTHING_TEXTILE', '👕', 'Clothing / Textile'],
      ['HARDWARE_BUILDING', '🧱', 'Hardware / Building'],
      ['OTHER', '✨', 'Other'],
    ],
  },
  {
    title: 'What kind and size is your business?',
    groups: [
      {
        key: 'business_type',
        label: 'Business type',
        options: [
          ['RETAILER', '🏪', 'Retailer (Dukaan)'],
          ['WHOLESALER', '📦', 'Wholesaler (Thok)'],
          ['DISTRIBUTOR', '🚚', 'Distributor / Godown'],
          ['MANUFACTURER', '🏭', 'Manufacturer'],
        ],
      },
      {
        key: 'business_size',
        label: 'Business size',
        options: [
          ['SMALL', '🏠', 'Small (1 shop / room)'],
          ['MEDIUM', '🏬', 'Medium (multiple rooms / small godown)'],
          ['BIG', '🏢', 'Big (warehouse / multi-branch)'],
        ],
      },
    ],
  },
  {
    title: 'How many people work here?',
    key: 'team_size_bucket',
    options: [
      ['JUST_ME', '🙋', 'Just me (1)'],
      ['SMALL_TEAM', '👥', 'Small team (2–5)'],
      ['GROWING', '👨‍👩‍👧‍👦', 'Growing (6–20)'],
      ['LARGE', '🏢', 'Large (20+)'],
    ],
  },
];

export default function OnboardingPage({ onComplete }) {
  const [step, setStep] = useState(0);
  const [profile, setProfile] = useState({
    business_category: '',
    other_category: '',
    business_type: '',
    business_size: '',
    team_size_bucket: '',
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const current = steps[step];

  const select = (key, value) => {
    setProfile((previous) => ({ ...previous, [key]: value }));
  };

  const canContinue = () => {
    if (step === 0) {
      return Boolean(profile.business_category)
        && (profile.business_category !== 'OTHER' || profile.other_category.trim());
    }
    if (step === 1) return Boolean(profile.business_type && profile.business_size);
    return Boolean(profile.team_size_bucket);
  };

  const finish = async () => {
    setBusy(true);
    setError('');
    try {
      await saveOnboardingProfile(profile);
      await onComplete();
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  };

  const readQuestion = () => {
    if (!('speechSynthesis' in window)) return;
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(current.title);
    utterance.lang = 'hi-IN';
    window.speechSynthesis.speak(utterance);
  };

  const renderCard = (key, option) => {
    const [value, icon, label] = option;
    const selected = profile[key] === value;
    return (
      <button
        key={value}
        type="button"
        aria-pressed={selected}
        onClick={() => select(key, value)}
        className={`flex min-h-24 flex-col items-center justify-center gap-2 rounded-2xl border-2 p-3 text-center transition-colors ${
          selected ? 'border-brand-600 bg-brand-50 text-brand-800' : 'border-surface-200 bg-white text-surface-800 hover:border-brand-300'
        }`}
      >
        <span aria-hidden="true" className="text-3xl">{icon}</span>
        <span className="text-sm font-semibold">{label}</span>
      </button>
    );
  };

  return (
    <main className="flex min-h-screen items-center justify-center bg-surface-100 p-4">
      <section className="w-full max-w-3xl rounded-3xl bg-white p-5 shadow-lg sm:p-8">
        <div className="mb-6 flex items-center justify-between">
          <p className="font-semibold text-brand-700">Set up your business · {step + 1} of 3</p>
          <button type="button" onClick={readQuestion} className="btn-secondary" aria-label="Read this question aloud">
            🔊 Read aloud
          </button>
        </div>
        <div className="mb-6 h-2 overflow-hidden rounded-full bg-surface-100">
          <div className="h-full rounded-full bg-brand-500 transition-all" style={{ width: `${((step + 1) / 3) * 100}%` }} />
        </div>
        <h1 className="text-2xl font-bold text-surface-900">{current.title}</h1>

        {step === 0 && (
          <>
            <div className="mt-5 grid grid-cols-2 gap-3 sm:grid-cols-3">
              {current.options.map((option) => renderCard('business_category', option))}
            </div>
            {profile.business_category === 'OTHER' && (
              <input
                value={profile.other_category}
                onChange={(event) => select('other_category', event.target.value)}
                placeholder="Type or use voice to name your business"
                className="input-field mt-4 min-h-12 w-full"
                aria-label="Other business category"
              />
            )}
          </>
        )}

        {step === 1 && current.groups.map((group) => (
          <div key={group.key} className="mt-5">
            <h2 className="mb-3 font-semibold text-surface-700">{group.label}</h2>
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              {group.options.map((option) => renderCard(group.key, option))}
            </div>
          </div>
        ))}

        {step === 2 && (
          <div className="mt-5 grid grid-cols-2 gap-3 sm:grid-cols-4">
            {current.options.map((option) => renderCard(current.key, option))}
          </div>
        )}

        {error && <p role="alert" className="mt-4 rounded-lg bg-red-50 p-3 text-sm text-red-800">{error}</p>}
        <div className="mt-8 flex justify-between gap-3">
          <button
            type="button"
            className="btn-secondary min-h-12"
            onClick={() => setStep((previous) => Math.max(0, previous - 1))}
            disabled={step === 0 || busy}
          >
            Back
          </button>
          {step < 2 ? (
            <button
              type="button"
              className="btn-primary min-h-12 min-w-32"
              disabled={!canContinue()}
              onClick={() => setStep((previous) => previous + 1)}
            >
              Next
            </button>
          ) : (
            <button type="button" className="btn-primary min-h-12 min-w-32" disabled={!canContinue() || busy} onClick={finish}>
              {busy ? 'Saving…' : 'Finish setup'}
            </button>
          )}
        </div>
      </section>
    </main>
  );
}
