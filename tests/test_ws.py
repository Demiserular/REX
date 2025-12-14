import asyncio
import websockets

async def main():
    async with websockets.connect('ws://127.0.0.1:8000/ws') as ws:
        print('Connected to websocket')
        await ws.send('hello')
        while True:
            msg = await ws.recv()
            print('Message:', msg)

if __name__ == '__main__':
    asyncio.run(main())
