// Stop the form when the price isn't a number.
function checkPrice() {
  const price = document.querySelector('#add-form input[name=price]').value;
  if (isNaN(parseFloat(price))) {
    alert('The price needs to be a number');
    return false;
  }
  return true;
}
