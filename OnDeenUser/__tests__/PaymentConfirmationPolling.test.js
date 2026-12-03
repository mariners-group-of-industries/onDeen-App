jest.mock('../src/redux/callapis/apimethodimp/commonapiMethod', () => ({
  callAuthorizedApi: jest.fn(),
}));
jest.mock('../src/redux/callapis/apimethodimp/apiHelper', () => ({
  makeApiCall: jest.fn(),
}));

const { callAuthorizedApi } = require('../src/redux/callapis/apimethodimp/commonapiMethod');
const { waitForConfirmedPaymentOrder } = require('../src/redux/callapis/CommonService');

const order = status => ({
  status: true,
  response: { status, confirmed: status === 'payout_pending' },
});

describe('waitForConfirmedPaymentOrder', () => {
  beforeEach(() => callAuthorizedApi.mockReset());

  it('keeps asking while the webhook is still confirming the order', async () => {
    callAuthorizedApi
      .mockResolvedValueOnce(order('confirming'))
      .mockResolvedValueOnce(order('confirming'))
      .mockResolvedValueOnce(order('payout_pending'));

    const result = await waitForConfirmedPaymentOrder({ payment_order_key: 'k' }, { delayMs: 0 });

    expect(result.confirmed).toBe(true);
    expect(callAuthorizedApi).toHaveBeenCalledTimes(3);
  });

  it('stops at once when the payment failed', async () => {
    callAuthorizedApi.mockResolvedValueOnce(order('payment_failed'));

    const result = await waitForConfirmedPaymentOrder({ payment_order_key: 'k' }, { delayMs: 0 });

    expect(result.status).toBe('payment_failed');
    expect(callAuthorizedApi).toHaveBeenCalledTimes(1);
  });

  it('gives up after the attempt limit and returns the last state', async () => {
    callAuthorizedApi.mockResolvedValue(order('confirming'));

    const result = await waitForConfirmedPaymentOrder({ payment_order_key: 'k' }, { attempts: 3, delayMs: 0 });

    expect(result.confirmed).toBe(false);
    expect(callAuthorizedApi).toHaveBeenCalledTimes(3);
  });
});
