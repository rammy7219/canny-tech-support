const hamburger = document.getElementById('hamburger');
const drawer = document.getElementById('mobile-drawer');
const revealElements = document.querySelectorAll('.reveal');
const forms = document.querySelectorAll('form[data-formspree]');
const scamChecker = document.getElementById('scam-checker');

function setMenuState(isOpen) {
  if (!drawer || !hamburger) return;
  drawer.classList.toggle('open', isOpen);
  hamburger.setAttribute('aria-expanded', String(isOpen));
  hamburger.setAttribute('aria-label', isOpen ? 'Close menu' : 'Open menu');
  const bars = hamburger.querySelectorAll('span');
  if (bars.length) {
    if (isOpen) {
      bars[0].style.transform = 'translateY(7px) rotate(45deg)';
      bars[1].style.opacity = '0';
      bars[2].style.transform = 'translateY(-7px) rotate(-45deg)';
    } else {
      bars[0].style.transform = '';
      bars[1].style.opacity = '1';
      bars[2].style.transform = '';
    }
  }
}

function closeMenu() {
  setMenuState(false);
}

if (hamburger && drawer) {
  hamburger.addEventListener('click', function (event) {
    event.preventDefault();
    event.stopPropagation();
    const isOpen = drawer.classList.contains('open');
    setMenuState(!isOpen);
  });

  drawer.querySelectorAll('a').forEach(function (link) {
    link.addEventListener('click', closeMenu);
  });

  document.addEventListener('click', function (event) {
    const clickedInside = hamburger.contains(event.target) || drawer.contains(event.target);
    if (!clickedInside) {
      closeMenu();
    }
  });

  window.addEventListener('resize', function () {
    if (window.innerWidth > 900) {
      closeMenu();
    }
  });
}

if (revealElements.length && 'IntersectionObserver' in window) {
  const observer = new IntersectionObserver((entries) => {
    entries.forEach((entry) => {
      if (entry.isIntersecting) {
        entry.target.classList.add('in');
        observer.unobserve(entry.target);
      }
    });
  }, { threshold: 0.15 });

  revealElements.forEach((element) => observer.observe(element));
} else {
  revealElements.forEach((element) => element.classList.add('in'));
}

forms.forEach(function (form) {
  form.addEventListener('submit', async function (event) {
    event.preventDefault();

    const submitButton = form.querySelector('[type="submit"]');
    const successMessage = document.getElementById(form.dataset.successId);
    const errorMessage = document.getElementById(form.dataset.errorId);
    const originalButtonText = submitButton ? submitButton.textContent : '';

    if (successMessage) successMessage.style.display = 'none';
    if (errorMessage) errorMessage.style.display = 'none';

    if (submitButton) {
      submitButton.textContent = 'Sending…';
      submitButton.disabled = true;
      submitButton.style.opacity = '0.7';
    }

    const formData = new FormData(form);

    try {
      const response = await fetch(form.action, {
        method: 'POST',
        body: formData,
        headers: { Accept: 'application/json' }
      });

      if (response.ok) {
        if (successMessage) {
          successMessage.style.display = 'block';
          successMessage.classList.add('animate');
          setTimeout(() => successMessage.classList.remove('animate'), 1400);
        }
        form.reset();
      } else {
        let payload = null;
        try {
          payload = await response.json();
        } catch (error) {
          payload = null;
        }
        if (errorMessage) {
          errorMessage.style.display = 'block';
        }
        console.error('Formspree error:', payload);
      }
    } catch (error) {
      if (errorMessage) {
        errorMessage.style.display = 'block';
      }
      console.error('Network error:', error);
    }

    if (submitButton) {
      submitButton.textContent = originalButtonText;
      submitButton.disabled = false;
      submitButton.style.opacity = '1';
    }
  });
});

if (scamChecker) {
  scamChecker.addEventListener('submit', function (event) {
    event.preventDefault();

    const message = document.getElementById('scam-message');
    const result = document.getElementById('scam-result');
    if (!message || !result) return;

    const text = message.value.trim().toLowerCase();
    const warningWords = [
      'urgent',
      'immediately',
      'verify',
      'password',
      'gift card',
      'bank details',
      'account suspended',
      'click here',
      'payment fee',
      'refund',
      'parcel',
      'delivery fee',
      'hmrc',
      'tax refund'
    ];
    const matches = warningWords.filter(function (word) {
      return text.includes(word);
    });

    if (!text) {
      result.textContent = 'Add the message or describe what happened so we can check for common warning signs.';
    } else if (matches.length >= 2) {
      result.textContent = 'Several common scam warning signs appear here. Stop, do not click links or share details, and verify through an official phone number or website you already know.';
    } else if (matches.length === 1) {
      result.textContent = 'This contains a common scam warning sign. Take a moment to verify who contacted you through a trusted, independent channel.';
    } else {
      result.textContent = 'No obvious warning words were found, but that does not prove the message is safe. Verify the sender through an official channel before you act.';
    }

    result.classList.add('visible');
  });
}
